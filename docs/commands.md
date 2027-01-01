# Commands

Each command, its own flags and its text output. The global flags (`--cached`, `--fresh`, `--max-age`, `--debug`, `--budget-json`, `--wait`, `--color`), the output modes (`--json`, `--jsonl`, `--full`), the `--max-requests` cap and errors are described on the pages that cover them:

- `--json` and `--full`: [JSON output](json-output.md) and its [--full](json-output.md#--full) section; `--jsonl`: [JSON Lines](json-output.md#json-lines---jsonl);
- `--cached` and `--fresh`: [--cached and --fresh](caching-and-budget.md#--cached-and---fresh);
- `--max-age`: [Limiting age with --max-age](caching-and-budget.md#limiting-age-with---max-age);
- `--max-requests`: [Capping requests with --max-requests](caching-and-budget.md#capping-requests-with---max-requests), next to what each command costs;
- `--debug`: [The --debug panel](debugging.md#the---debug-panel);
- `--budget-json`: [--budget-json](caching-and-budget.md#--budget-json);
- `--wait`: [Waiting out the rate limit with --wait](caching-and-budget.md#waiting-out-the-rate-limit-with---wait);
- `--color`: [Color](debugging.md#color);
- error messages: [Errors](errors.md);
- the files `backup` writes: [Backups](backups.md);
- the server `mcp serve` runs for an MCP client: [MCP server](mcp.md);
- questions no command can answer, because the Discogs API has no endpoint for them or the CLI only reads: [What the Discogs API cannot answer](api-limits.md).

## search

Search the Discogs database. Aliases: `find`, `query`.

```bash
agent-discogs search "The Downward Spiral"
agent-discogs search release "The Downward Spiral" --year 1994
agent-discogs search artist "Nine Inch Nails" --limit 10
agent-discogs search label "Nothing Records"
agent-discogs search release "The Downward Spiral" --release-type all
agent-discogs search release "When The Whip Comes Down" --release-type unofficial
agent-discogs search release --artist "Nine Inch Nails" --sort date_added --desc
agent-discogs search release --artist "Nine Inch Nails" --release-type all --added-since 2026-07-08
agent-discogs search release --artist "Nine Inch Nails" --year 1994 --release-type unofficial --limit 100 --owned
```

### Types and paging

Prefix a type (`release`, `master`, `artist`, `label`) to narrow results. Use `--limit` (1-100, default: 5) for page size.

A release or master row shows its title, year, country, first label and catalog number, formats, Discogs' community counts and, for a release, its master: `@r847868 "Nine Inch Nails - The Downward Spiral" 1994 US · Nothing Records 92346-2 · CD, Album · have 7,544 · want 1,113 → @m3719`. `have` is how many Discogs users own the release and `want` how many want it, both from the search page itself, so they cost no request (`--json`: `have`, `want`). A count Discogs did not send is left out; `0` is shown.

Discogs occasionally returns a result whose type is not one of those four, or has none. Such a row has no ref, because nothing says what its ID refers to: it reads `id 9001 [playlist] "..."` in text (`[no type]` when Discogs sends none) and carries `id` instead of `ref` under `--json`. The rest of the page prints as usual.

To continue, paste the `Next page:` command printed under the results: the default `--release-type official` filter is applied client-side, so continuation is a cursor (`--after`), not a page number, and the total is an upper bound (`≤N`).

`--release-type unofficial` is filtered by Discogs itself (`format=Unofficial Release`), so it shows an exact total and pages with `--page`; combined with `--format` it falls back to the client-side scan, because Discogs cannot reliably combine two format filters. `--page` (from 1) works with those server-side pages, `--release-type all`, and artist/label searches.

Discogs' "Unofficial Release" covers bootlegs, counterfeits and pirate copies alike, and no field tells them apart, so `--release-type unofficial` returns all three. It is the list of the releases tagged unofficial, not of bootlegs. `official` only means that a release has no such tag: it verifies no authorization, and keeps a release tagged only "Partially Unofficial". Which rows are bootlegs takes a check of each one's master and recordings: the bundled pressings skill (`agent-discogs skills get pressings --ref discogs-domain`, section "Unofficial Releases: Bootlegs, Counterfeits, Pirates") describes how.

A search needs a query or at least one non-blank filter; an out-of-range `--limit`/`--page` or an empty search fails with `invalid_argument` before any request.

A query starting with `-` goes after `--` (`agent-discogs search --release-type all -- -ambient`); the printed `Next page:` command always puts the type and query there, so it pastes back unchanged, unless a value holds a character the text view rewrites (see below).

The `Next page:` / `Continue scan:` command under any list repeats what you typed (the query, the filters, a username), and the text view prints a tab, a line break or another control, bidi or invisible character as a space or an escape such as `\u202e`, so a command repeating one would run another search. Such a run prints a note in place of the command, naming the first value affected and the character: `Next page: not printed, because --country holds U+0009, which a pasted command would not keep. Run the same command with --page 2.` (`--after CURSOR` after a client-side scan). Add that `--page` or `--after` to the command you ran, before any `--`; it is the one case where you add it by hand. `--json` is unaffected: it prints no command.

### Filters

Filters: `--anv`, `--artist`, `--barcode`, `--catno`, `--country`, `--credit`, `--format`, `--genre`, `--label`, `--release-type {official,unofficial,all}` (default: official), `--style`, `--title`, `--track`, `--year`. Use `--json` for JSON output (see [JSON output](json-output.md)).

Four filters search fields the query alone mixes together. Each works with or without a query and with every other filter, and costs what the same search costs without it:

| Flag | Matches |
|---|---|
| `--credit` | a person credited on a release or master (an engineer, producer, mixer, ...) |
| `--track` | track titles |
| `--title` | release titles; on `search artist` and `search label`, the artist's or label's own name. Sent to Discogs as `release_title`; the header and the `Next page:` command keep `title` |
| `--anv` | artist name variations (the name as credited on a release) |

```bash
agent-discogs search release --artist "Horace Silver" --credit "Rudy Van Gelder" --format Vinyl
agent-discogs search release --track "So What" --artist "Miles Davis"
agent-discogs search release --title "Kind of Blue"
agent-discogs search artist --anv "Trane"
```

Discogs answers a filter it cannot match on a search type with an empty page, which reads as "nothing found", so the CLI refuses these before any request with `invalid_argument`: `--credit` and `--track` on `search artist` or `search label`, and `--anv` on `search release`, `search master` or `search label`. An untyped search takes all four.

`--credit` is a broad match: `"Van Gelder"` finds about as many releases as `"Rudy Van Gelder"`, quoting the name does not make it an exact-phrase match, and the first rows of `--credit "Rudy Van Gelder"` alone were a Debussy and a Bach album. Narrow it with `--artist`, `--genre`, `--format` or `--year`. Adding a role word (`"Rudy Van Gelder Engineer"`) returns nothing. `get releases @a... --role` cannot replace it: for one engineer, 300 discography rows held only the roles Appearance, Mixed by, Remix and Producer, so `--role Engineer` matched nothing. To see what a person did on a given release, use `get credits @r...`.

`--barcode` is matched against a release's identifier text, not only as a UPC/EAN: it also finds pressings by their matrix/runout etching, the one search that does. Other identifier types (label codes, for instance) have not been checked, so do not rely on them. For example, this finds the UK LP pressings whose runout contains `A3 TOWNHOUSE`:

```bash
agent-discogs search release --artist "Human League" --barcode "A3 TOWNHOUSE" --country UK --format LP --release-type all
```

Type a barcode as digits without spaces (`--barcode 602527826486`): `"6 02527 82648 6"` also matched an unrelated release. The value is matched as text, not as a number, so the barcode without its check digit (`60252782648`) found the same releases. Discogs writes some etchings in more than one way, so try each spelling (`TOWNHOUSE` and `TOWN HOUSE`): one can miss releases the other finds.

A match is a lead, not proof of an edition, even when one row comes back. Contributors type the identifier text, pressings from different plants and reissues can share a barcode, a counterfeit copies it, and an entry can lack a mark that the copy has. [Matching a Copy to an Edition](../src/agent_discogs/skills/pressings/references/pressings-guide.md#matching-a-copy-to-an-edition) continues from this search: it narrows one barcode by format, country and catalog number, then compares the runouts and the plants of the releases left, for a copy they settle and for one they do not. `agent-discogs skills get pressings --ref pressings-guide` prints the same page, and [What commands cost](caching-and-budget.md#what-commands-cost) has the requests of each step.

### Sorting

`search release ... --sort date_added` orders results by when they were added to Discogs; add `--desc` for newest first.

The parameter is undocumented: Discogs lists no sort keys for search, and it has only been seen working on release searches, so `--sort` on any other search (or `--desc` without `--sort`) fails with `invalid_argument` before any request. If Discogs ever drops it, results will most likely come back in relevance order with no error.

With the default `--release-type official` filter, the client-side scan keeps the server's order, and the printed `Next page:` command keeps `--sort` and `--desc`.

### Client-side scans

Client-side scans (`--release-type official`, or `unofficial` with `--format`; `get releases --role`; `get releases @l... --year`; `get versions --release-type official`, or `unofficial` with `--format`; `get collection` with a filter; `get inventory` with a filter) read Discogs' largest pages, 100 rows each, until `--limit` rows match or the list ends. There is no cap by default, so a sparse filter over a long list can take many requests.

To bound one, pass `--max-requests N` (see [Capping requests with --max-requests](caching-and-budget.md#capping-requests-with---max-requests)).

When Discogs answers 429 partway through a scan, the rows read so far are returned with a `Continue scan:` command and a `scan stopped: rate limited` note (`stop_reason: "rate_limited"` and `retry_after` in JSON), exit 0; a 429 on the first page is an error.

### Releases added since a date

`search release ... --added-since YYYY-MM-DD` lists the releases added to Discogs on or after that day (inclusive, from midnight UTC), newest first, each row ending in its added day in UTC (`· added 2026-09-01`; `added`, a full RFC 3339 timestamp, under `--json`).

It is **experimental**: Discogs has no date filter and search results carry no added date, so it walks the undocumented `date_added` search order and looks up each release to read its date (the SDK's `releases_added_since()`), stopping at the first release older than the cutoff.

It is complete only while Discogs keeps that order; when a looked-up date breaks it, the command fails with `bad_response` rather than return a doubtful list (the responses are cached, so a plain retry repeats the error for up to six hours; `--fresh` asks Discogs again).

- **The boundary** is that first older release, shown below the rows, and also when there are none, so an empty result shows that Discogs did return older releases:

  ```
  Boundary: @r352665 · added 2005-01-04T07:17:26Z · first release before the cutoff (no local --release-type filter applied)
  ```

  It is not one of the matches: the count, `total` and `--limit` leave it out, and it is the first older release of the scan before any local `--release-type` filtering, so it may be of another release type. It bounds the window only as far as Discogs kept the `date_added` order. There is none when the search ran out of results before the cutoff or stopped at `--max-requests`. It costs nothing: the scan already looked it up.
- Each release the search matches in the window, before `--release-type` filtering, is looked up, on top of the search pages and the one release that ends the scan (counts in [What commands cost](caching-and-budget.md#what-commands-cost)); the lookups already made are free while their responses are cached (six hours from storage), so a repeat of a run that finished costs nothing and one that stopped at `--max-requests` or on a 429 continues past them.
- There is no cap by default: `--max-requests N` stops it after N sends, and the result then ends with `Stopped at --max-requests N: the result may be incomplete` (JSON: `complete: false`; `total` counts the rows found). Pass `--max-requests` if your tool calls have a time limit.
- `--json` is `{"complete","total","boundary","results"}` (`boundary` only when there is one), with no `pagination` and nothing to continue: see [JSON output](json-output.md#releases-added-since-a-date).
- A 429 partway through fails the command with `rate_limited`, and a rerun after `retry_after` resends none of the lookups already made. With [`--wait`](caching-and-budget.md#waiting-out-the-rate-limit-with---wait) the lookups wait once the allowance is spent, which makes a 429 less likely.
- The whole window comes back unless you pass `--limit`, which cuts the rows, not the requests.
- `--release-type official` (the default) and `unofficial` with `--format` filter on the looked-up formats at no extra request; `unofficial` alone is filtered by Discogs (`format=Unofficial Release`), which saves the lookups of official releases.
- It needs an explicit `search release ...` and rejects `--sort`, `--desc`, `--page` and `--after` (`invalid_argument`, before any request).
- Under `--cached`, any lookup the cache does not hold fails the command with `cache_miss`.

### Marking rows with --owned

`--owned` marks every release row with the copies in your own Discogs collection, on `search`, `get versions`, `get releases` (artist and label) and `get inventory`. A row ends in `· owned` (one copy), `· owned ×2` (two or more), `· not owned`, or `· owned ?` when it is undecided (below). In `--json`, each row gets `owned`, the count, and on `search` and `get inventory` the document gets a `collection` object (see [JSON output](json-output.md#owned-rows)).

It is not the `have 1,234 · want 56` on a row, which are Discogs' community counts: how many Discogs users own that release and how many want it. `owned` is the authenticated user's own copies.

```bash
agent-discogs search release --artist "Nine Inch Nails" --year 1994 --release-type unofficial --limit 100 --owned
agent-discogs get versions @m3719 --country US --owned
agent-discogs get releases @a3857 --role Main --owned --max-requests 6
```

- **Release rows only.** A collection holds releases, and a master is not something you own, so master, artist and label rows (an untyped search, or an artist's discography, lists some) get no mark; to ask whether you own any pressing of a master, use [`get owned @m...`](#owned) (each collection record carries its release's master id, which [`get collection --json`](#collection) rows show as `master`). `search artist|label|master ... --owned` and `--owned` with `--added-since` fail with `invalid_argument` before any request, as does `--owned` on any `get` noun the [flags table](#flags-per-noun) does not give it. A page with no release row reads nothing. On `get inventory` a row is looked up by its listing's release id (never the listing's own id), and a listing with no release id reads `owned ?` (JSON `owned: null`).
- **It needs a user.** A token or OAuth credentials name one; a consumer key/secret or no credentials do not, and the command fails with `auth_required` before any request (see [Errors](errors.md#--owned---in-wantlist-get-owned-get-collection-get-lists-and-get-wantlist-need-a-user)). It reads only the authenticated user's own collection: there is no `--user` flag.
- **Where the count comes from.** On `get versions` and `get releases`, Discogs sends the authenticated user's own count on every row (`stats.user.in_collection` in `--json --full`), so `--owned` reads it from the row and sends nothing more: no username, no collection page, no `collection` object, whatever the number of refs. A release row that carries no count reads `· owned ?` (JSON `owned: null`), with no note and no request to decide it. On `search` and `get inventory`, whose rows carry no reliable count, `--owned` reads your whole collection (below).
- **Cost.** Nothing on top of the listing on `get versions` and `get releases`. On `search` and `get inventory`, after the listing page, the username, then your whole collection (the "All" folder), read once per command (counts in [What commands cost](caching-and-budget.md#what-commands-cost)). Every response is cached for six hours, so a rerun costs nothing once the read completed and its responses are still cached; after a read cut short (`--max-requests` or a 429) it sends the pages not read.
- **`--max-requests N`** caps this read together with the rest of the command ([what it counts and where it is accepted](caching-and-budget.md#capping-requests-with---max-requests)). A server-side listing page is always sent, so a cold `search release ... --release-type all --owned --max-requests 1` sends the listing and reads no collection: the rows read `owned ?`, and with the cap already spent before the username, nothing is asked (JSON `owned: null`, `collection.records_read: 0`, `total_records: null`); `--max-requests 3` is the listing, the username and one collection page. A collection too big for the cap leaves the rows it did not reach `owned ?`, with a note saying how much was read (below).
- **A collection read that stops early** (`search` and `get inventory`; the cap, a 429, or a [collection that changed between pages](caching-and-budget.md#lists-that-change-between-pages), whose note reads `stopped: the list changed between pages` and ends `Rerun with --fresh to read every page anew.`) never claims a release is not owned: a row found in the part read shows the count found so far (it may be short), and any other row reads `· owned ?` (JSON `owned: null`). A note before the footer says why: `Owned: the collection read stopped at --max-requests 2 (100 of 250 records read): "owned ?" rows are not in the part read, and a count may be short.` or `... the collection read was rate limited, retry in 30s (100 of 250 records read): ...`. Rerun with a higher `--max-requests`, or after the wait. A 429 on a later collection page keeps the records read. A 429 on the username or the first collection page, or a listing scan that already stopped on one (`pagination.stop_reason: "rate_limited"`; the collection is then not read at all, with no request), leaves every release row `owned ?`; the command still succeeds, and JSON `collection` is `{"complete":false,"records_read":0,"total_records":null,"stop_reason":"rate_limited","retry_after":N}` (the listing's `retry_after` in the second case).
- **Paging.** The printed `Next page:` / `Continue scan:` command repeats `--owned`, so the next page is marked too, reusing the collection pages still cached.
- **Freshness and `--cached`.** A mark is as old as what it was read from, cached for six hours: the listing page on `get versions` and `get releases`, the collection on `search` and `get inventory`. A record added to your collection within the last six hours may still show as not owned; `--fresh` re-reads the listing, or the collection. Under `--cached`, a collection page the cache does not hold fails `search` and `get inventory` with `cache_miss`, and `get versions` and `get releases` send nothing and need only the listing's own cached requests ([--cached and --fresh](caching-and-budget.md#--cached-and---fresh)).

### Marking rows with --wanted

`--wanted` marks every release row with whether it is on your own Discogs wantlist, on `search`, `get versions` and `get releases` (artist and label). A row ends in `· wanted`, `· not wanted`, or `· wanted ?` when it is undecided (below), after the `--owned` mark when both flags are given: `@r847868 1994 US · Nothing Records 92346-2 · CD, Album · have 7,544 · owned · wanted`. In `--json`, each release row gets `wanted`: `true`, `false` or `null`, and on `search` the document gets a `wantlist` object (see [JSON output](json-output.md#wanted-rows)).

```bash
agent-discogs get versions @m3719 --country US --owned --wanted
agent-discogs search release --artist "Nine Inch Nails" --year 1994 --release-type all --wanted
```

- **Release rows only.** A wantlist holds releases, so master, artist and label rows get no mark. `search artist|label|master ... --wanted` and `--wanted` with `--added-since` fail with `invalid_argument` before any request, as does `--wanted` on any `get` noun the [flags table](#flags-per-noun) does not give it; on `get inventory` the error points at `--in-wantlist`, which keeps only the listings whose release you want. A page with no release row reads nothing.
- **It needs a user**, like `--owned` (see [Errors](errors.md#--owned---in-wantlist-get-owned-get-collection-get-lists-and-get-wantlist-need-a-user)): `--wanted reads your own Discogs account, but no credentials are set.`
- **Where the answer comes from.** On `get versions` and `get releases`, every row carries the authenticated user's own want count (`stats.user.in_wantlist` in `--json --full`): 1 or more is wanted, 0 is not, and a row without it reads `· wanted ?` (JSON `null`). Nothing more is sent: no username, no wantlist page, no `wantlist` object. On `search`, whose rows carry no reliable flag, `--wanted` reads your whole wantlist once, after the listing page: the username (shared with `--owned`), then your wants (counts in [What commands cost](caching-and-budget.md#what-commands-cost)). Every response is cached for six hours, so a rerun costs nothing once the read completed and its responses are still cached; after a read cut short (`--max-requests` or a 429) it sends the pages not read.
- **`--max-requests N`** caps the wantlist read the way it caps the `--owned` collection read ([what it counts and where it is accepted](caching-and-budget.md#capping-requests-with---max-requests)): with nothing left of it after the listing (and the collection read), not even the username is asked for (JSON `wanted: null`, `wantlist.wants_read: 0`, `total_wants: null`).
- **A wantlist read that stops early** never claims a release is not wanted: a release found in the part read is `wanted`, any other row reads `· wanted ?` (JSON `null`), and a note before the footer says why: `Wantlist: the read stopped at --max-requests 3 (100 of 250 wants read): "wanted ?" rows are not in the part read.` (`was rate limited, retry in 30s` for a 429; `stopped: the list changed between pages`, then `Rerun with --fresh to read every page anew.`, for a [wantlist that changed between pages](caching-and-budget.md#lists-that-change-between-pages)). A 429 on a later wants page keeps the wants read. A 429 on the username or the first wants page leaves every release row `wanted ?`, and after a listing scan or an `--owned` collection read that already stopped on a 429 the wantlist is not read at all (no request; JSON `wantlist.stop_reason: "rate_limited"`, `wants_read: 0`). The command still succeeds.
- **Paging and freshness.** The printed `Next page:` / `Continue scan:` command repeats `--wanted`. A mark is as old as what it was read from, cached for six hours: the listing page on `get versions` and `get releases`, the wantlist on `search`; `--fresh` re-reads it. Under `--cached`, `search ... --wanted` fails with `cache_miss` when the username or a wants page is not cached, and nothing is sent; `get versions` and `get releases` need nothing beyond the listing's own cached requests ([--cached and --fresh](caching-and-budget.md#--cached-and---fresh)).

## get

Get entity details by noun and ref. Aliases: `fetch`, `show`.

`agent-discogs get versions --help` shows the help of one noun: what it takes in place of `REF`, its flags with what each does there, which flags cannot go together, and examples. It works for every noun, with or without a ref, needs no credentials and sends nothing. `agent-discogs get --help` covers all the nouns at once, and so does `--help` after a word that is no noun.

```bash
agent-discogs get release @r352665
agent-discogs get release @r352665 --master-year
agent-discogs get artist @a3857
agent-discogs get master @m3719
agent-discogs get label @l647
agent-discogs get tracklist @r352665
agent-discogs get releases @a3857 --limit 20
agent-discogs get versions @m3719 --country US --format Vinyl
agent-discogs get price @r352665
agent-discogs get stats @r847868 @r352665 --currency EUR
agent-discogs get owned @r352665 @r847868
agent-discogs get owned @m3719
agent-discogs get versions @m3719 --country US --owned
agent-discogs get collection --sort added --desc
agent-discogs get collection --style Techno --format 12\" --max-requests 20
agent-discogs get collection --value
agent-discogs get collection --count-by genre --top 10
agent-discogs get collection --duplicates master --format Vinyl
agent-discogs get collection --distinct release --format CD --artist-ref @a3857
agent-discogs get collection --random 3 --genre Jazz
agent-discogs get wantlist
agent-discogs get wantlist --for-sale --max-price 20 --currency EUR --max-requests 60
agent-discogs get inventory redscroll --sort price
agent-discogs get inventory redscroll --condition NM --ships-from Germany --max-requests 20
agent-discogs get inventory redscroll --in-wantlist --condition VG+ --max-requests 60
agent-discogs get lists
agent-discogs get list 123
```

Nouns: `artist`, `collection` (takes no ref), `credits`, `identifiers` (alias `ids`), `inventory` (takes a seller's username), `label`, `list` (takes a list id), `lists` (takes no ref), `master`, `owned`, `price`, `release`, `releases`, `stats`, `tracklist`, `versions`, `wantlist` (takes no ref). Use `--json` for JSON output.

### release

`release` output carries inline refs for its artists and label (`[@a...]`, `[@l...]`), plus country, release date, and the day the release was added to Discogs (`Country: US · Released: 1994-03-08 · Added: 2007-02-23`; the date is the one in the timestamp's own offset, and the field is omitted when Discogs has none).

Under `--json` that date is `added`, a full RFC 3339 timestamp such as `2007-02-23T01:13:39-08:00`. It answers "is this a new entry or an old one?" at no extra request.

Unknown date parts are left out, in text and `--json` alike: Discogs' year `0` is omitted, and a release date drops a zero month or day (`1994-05-00` shows as `1994-05`, `1994-00-00` as `1994`, and the text view prints no `Released:` when that equals the year).

Its format lists one entry per physical format, separated by `;`: the quantity when above one, the name, then descriptions and free text in parentheses (`Format: 2×Vinyl (LP, Album, 180g, Gatefold); CD (Album)`; `--json` carries the same string).

`Genres:` and `Styles:` are `;`-separated too (`Genres: Rock; Folk, World, & Country`), on `get release` and `get master` alike, because the genre `Folk, World, & Country` has commas; `--json` carries them as arrays (`"genres":["Rock","Folk, World, & Country"]`).

`-v, --verbose` on `release` appends notes, credits, identifiers, and [companies](#companies-and-images) in one call, at no extra request; `-c, --compact` replaces the tracklist with a one-line `Tracks: 14 (65:01)` summary; the total is omitted when any track lacks a duration or has one that is not a number of minutes and seconds (use `tracks` when the tracklist is what you want).

`--include GROUP`, with `--json` or `--jsonl`, adds only the parts of `-v` you name: `notes`, `credits`, `identifiers`, `companies` or `images`. Repeat it for more than one; order and repetition do not matter. It sends no extra request, and leaving out the images makes most of the difference in size: they are often half of a `-v` document.

```bash
agent-discogs get release @r847868 --include notes --include companies --json
agent-discogs get release @r847868 @r352665 -c --include identifiers --jsonl
```

It does not go with text output, with `-v` (every group) or with `--full` (the complete record).

`--master-year` ends the `Master:` line with the year Discogs lists for the master, which can differ from this pressing's and does not prove when the first edition came out: `get release @r352665 --master-year` prints `Master: @m3719 (1994)` for a 2004 release (`--json`: `master_year` next to `master`; `--json --full`: a top-level `master_year` beside the record's keys). For a release that has a master it sends `GET /masters/{id}` after the release is read, the request `get master` sends, so the two share the cache and releases of one master share one request (except under `--fresh`; counts in [What commands cost](caching-and-budget.md#what-commands-cost)). A release with no master has no `Master:` line and sends nothing more; a master year Discogs does not know (`0`) prints no year. Two failures of that request leave the release whole, with exit code 0: a `--cached` miss and a deleted master (404) print the reason in place of the year (`Master: @m3719 · ✗ Not cached: GET /masters/3719`), and `--json` carries `master_year_error` (`code` `cache_miss` or `not_found`, and `message`) instead of `master_year`. Any other failure of it (a 429, a 5xx, a connection error, a response that does not parse) fails the ref as usual: its `✗` block, exit 1, the release not printed; the release is cached by then (not under `--fresh`), so a rerun costs only the master request. A missing year or a failed lookup says nothing about when the release first came out.

Index tracks (a suite or medley split into parts) list their sub-tracks indented beneath them. The compact count includes each part, and the total sums the parts' durations; when a part is untimed, the index track's own duration stands in for the suite.

### Companies and images

`release -v` ends with the companies the release names, one line per role in Discogs' order: the role, the company, its label ref and its catalog number when Discogs has one. A company in two roles has two lines. An excerpt, two of this release's 16 lines:

```
Companies: @r847868 "The Downward Spiral"

Glass Mastered At: Specialty Records Corporation [@l27576]
Pressed By: Specialty Records Corporation [@l27576]
```

They can tell apart pressings that share a barcode and a catalog number but come from different plants. A company with no id prints without a ref, one with no name as `(no name)`, and a release with none as `(no companies listed)`. The names come with the release: no company is looked up.

Images are in JSON output only (`--json` or `--jsonl`): `release -v --json`, or `release --include images --json`, lists the URL of each full-size image, such as a label photo, under [`images`](json-output.md#companies-and-images). The CLI never downloads an image.

### Profiles and notes

`artist` and `label` print a profile, cut to about 300 characters, `release -v` prints the release notes, and `list` prints the list's whole description. Discogs writes links and formatting into these fields as markup, which its website renders; the CLI converts it in the text view and the `--json` projection alike, so a link to another entity arrives as a ref you can pass straight back to `get`:

| Discogs markup | Printed |
|---|---|
| `[a3857]`, `[l647]`, `[r352665]`, `[m3719]`, and the title-only `[r=352665]`, `[m=3719]` | the ref: `@a3857`, `@l647`, `@r352665`, `@m3719` |
| `[a=Name]`, `[l=Name]` | `Name` (not resolved to a ref: that would take a search per name, which may not match exactly) |
| `[url=https://host/path]text[/url]` | `text (host)`, without a leading `www.` |
| `[url]https://host/path[/url]` | `host` |
| `[g1.2.3]` (a database guideline), `[t=262]` (a forum topic) | the text Discogs shows: `RSG §1.2.3`, `Forum Topic #262` |
| `[b]`, `[i]`, `[u]`, `[s]` and their closing tags | the text alone; with color on, bold, italic, underlined or struck through |
| anything else in brackets, uppercase tags included (`[A3857]`, `[Booklet]`), and a ref tag whose id has more than 18 digits | unchanged |

An opening tag Discogs never closes ends with the field, and a closing tag with nothing to close is dropped. The cut (profiles only; notes and list descriptions are never cut) counts the converted text and never splits a ref. `--json --full` keeps these fields exactly as Discogs sent them, markup included.

### credits and identifiers

`credits` lists who did what on a release, grouped by role, each person with an artist ref unless Discogs links the credit to no artist. It includes credits Discogs files on individual tracks and sub-tracks: each person appears once per role with the tracks the credit covers, and no track list means all tracks or tracks Discogs does not specify.

`identifiers` lists barcodes, matrix/runout etchings, and other codes: the data that can tell two pressings with the same catalog number apart. When a release lists no runout, its runout is unknown, not different.

### stats

`get stats @r... [@r...]` prints, for one or more releases (typed refs or raw ids), the numbers that compare pressings: how many Discogs users have each release and want it, its community rating, how many copies are for sale and the lowest asking price, with the currency named. One line per release, blocks separated by a blank line:

```
$ agent-discogs get stats @r847868 @r352665
@r847868 "The Downward Spiral" by Nine Inch Nails 1994 · have 7,618 · want 1,355 · rating 4.43/5 (602 votes) · for sale: 45 from EUR 0.80

@r352665 "The Downward Spiral" by Nine Inch Nails 2004 · have 1,978 · want 734 · rating 4.76/5 (251 votes) · for sale: 9 from EUR 72.00
```

- **Where the numbers come from.** `have`, `want` and the rating come from the release record (`GET /releases/{id}`, the request `get release` and `get price` send); the count for sale and the lowest price come from the release's Marketplace stats (`GET /marketplace/stats/{id}`, the request `get price` and `get wantlist --for-sale` send), which name the currency the price is in. A part Discogs did not send is left out: no rating when nobody voted, no `have`/`want` without community data. The votes count the users who rated the release, so they say how much it is liked. They are not Discogs' data-quality votes on whether the entry is correct, and neither kind authenticates a copy.
- **The market line** is `· for sale: N from CUR 12.50`, the amount with the ISO code Discogs sent, never a symbol, as on `get wantlist --for-sale`. Discogs sends no count and no price (`null`) when nothing is for sale, and also when the release is blocked from sale: both print `· for sale: 0`. A count with no price prints `· for sale: 3`, with no `from`.
- **`--currency CODE`** (`USD`, `GBP`, `EUR`, `CAD`, `AUD`, `JPY`, `CHF`, `MXN`, `BRL`, `NZD`, `SEK`, `ZAR`, any case; Tab completes it) is sent as `curr_abbr` on the stats request only, so the price is in that currency. Without it Discogs prices in the account's buyer currency, or USD when the credentials name no account (a consumer key/secret), and the line names it either way. An unknown code fails with `invalid_argument` before any request. The release record cannot be asked for another currency: Discogs ignores `curr_abbr` there.
- **Cost.** The release is read first, then its Marketplace stats, both cached for six hours (counts in [What commands cost](caching-and-budget.md#what-commands-cost)), so a release that does not exist sends no stats request. No username, profile or seller settings are needed, and no credentials beyond what `get release` needs.
- **Errors are per ref**, as for every several-ref `get`: a ref that is not a release (`@m3719 is a master, not a release. List its releases with 'agent-discogs get versions @m3719' and pass one release ref.`), a 404, a 429 or a `--cached` miss on either request makes that ref its `✗` block (JSON: a `{"ref","error"}` item), never a line with half the numbers; the other refs still run, and the command exits 1. Any flag but those of [Flags per noun](#flags-per-noun) fails with `invalid_argument` before any request.
- **`--json`**: `{"ref","title","artists","year","community":{"have","want","rating","votes"},"market":{"for_sale","lowest","currency"}}`, with `"blocked": true` in `market` for a release blocked from sale; `--json --full`: `{"release": <the release record>, "marketplace_stats": <the stats record>}`. See [JSON output](json-output.md#stats).

### owned

`get owned @r... [@r...]` tells whether the authenticated user owns each release, and in which folders:

```
@r352665 owned ×2: Vinyl, Uncategorized
@r847868 not owned
```

It asks about one release at a time (`GET /users/{username}/collection/releases/{id}`), so it is the cheap way to check a few refs; for a page of rows, use `--owned` instead. Several refs work as with the other nouns: blocks separated by a blank line, a failing ref as its `✗` block, exit 1 if any failed. A raw id (`get owned 847868`) is a release; a ref of another type than a release or a master fails with `invalid_argument`.

- **Cost:** the username is read once per command, then each ref, and the folder list when any ref is owned (counts in [What commands cost](caching-and-budget.md#what-commands-cost)). A copy in a folder Discogs does not name adds no folder name: when `--max-requests` leaves no request for the list, folders are named by id (`folder 5`); with no names at all the text is `@r352665 owned` (no colon) and JSON has no `folders`.
- **`--json`:** `{"ref":"@r352665","owned":2,"folders":["Vinyl","Uncategorized"]}`, or `{"ref":"@r847868","owned":0}` when not owned; several refs give a list, with `{"ref","error"}` items for failures. `--json --full` is `{"instances":[...]}`, the collection records as the SDK normalizes them (each names its folder by id), and sends no folder-list request.
- **Needs a token or OAuth**, like `--owned` (`auth_required` before any request otherwise). The flags it takes are in [Flags per noun](#flags-per-noun).

#### A master: any pressing

`get owned @m...` tells whether you own any release of a master, and which:

```
@m3719 owned ×3 in 2 releases
  @r847868 owned: Vinyl
  @r352665 owned ×2: Vinyl, Uncategorized
```

The header counts the copies (from two, as for a release) and the releases (`owned in 1 release` for one copy); each indented line is what `get owned @r...` prints for that release. Releases come in the order of their first copy in the collection, and each one's folder names in the order its copies list them. Nothing owned reads `@m3719 not owned`.

- **One read of the whole collection.** Discogs has no endpoint keyed by master, so the first master ref reads your whole collection (the "All" folder, the pages `--owned` and a filtered `get collection` read) and every master ref of the command is answered from it, matched on each record's `basic_information.master_id` (a record with no master matches none). The read happens once per command, `--fresh` included. Release refs keep their own request.
- **Cost:** the username, then your whole collection, whatever the number of master refs or the master's versions, plus the folder list when any copy is found (none under `--json --full`); counts in [What commands cost](caching-and-budget.md#what-commands-cost). Every response is cached for six hours, so a repeat, another master or a later `--owned` read of the same pages costs nothing once the read completed and its pages are still cached; a read cut short by a 429 (`owned ?`, `owned: null`) sends the pages not read on the next run.
- **No master check.** No master request is sent: a master that does not exist reads `not owned`, as one you own nothing of.
- **A 429 stops the read**, as do `--max-requests` ([a stop](#several-refs)) and a collection that changed between pages ([Lists that change between pages](caching-and-budget.md#lists-that-change-between-pages)). The answer is what the part read holds, and a note says how much was read: `Owned: the collection read was rate limited, retry in 30s (100 of 250 records read): "owned ?" rows are not in the part read, and a count may be short.` A master with no copy in that part reads `@m3719 owned ?` (JSON `owned: null`), never `not owned`. A 429 or the cap on the folder list keeps the answer too, its folders named by id (`folder 5`). After a 429 the list is not asked for again in that command: every later ref names its folders by id. The exit code stays 0.
- **`--cached`:** the username or a collection page the cache does not hold fails each master ref with `cache_miss`, with nothing sent.
- **`--json`:** `{"ref":"@m3719","owned":3,"releases":[{"ref":"@r847868","owned":1,"folders":["Vinyl"]},{"ref":"@r352665","owned":2,"folders":["Vinyl","Uncategorized"]}],"collection":{"complete":true,"records_read":250,"total_records":250}}`, or `{"ref":"@m3719","owned":0,"collection":{...}}` when not owned (no `releases`). Every master document carries the read's `collection` object, as `--owned` documents do. `--json --full` is `{"instances":[...],"collection":{...}}`: the matching collection records as the SDK normalizes them, in collection order, folders by id, with no folder-list request. See [JSON output](json-output.md#owned-rows).

### collection

`get collection` lists your own Discogs collection, one row per copy (a release you own twice shows twice), five a page by default:

```
Collection: me (page 1, 5 of 250 records)

@r847868 "Nine Inch Nails - The Downward Spiral" 1994 · Nothing Records 92346-2 · CD (Album) · folder Vinyl · added 2024-01-04 · rating 4
...

Next page: agent-discogs get collection --page 2
```

Each row is the ref, `artist - title` (just the artist when Discogs sent no title), year, label and catalog number, format, then the copy's folder by name (`· folder 123` for one the folder list does not name), `· added YYYY-MM-DD` (the day it was added to the collection, in the timestamp's own offset, as JSON `added` gives it) and `· rating N` when you rated it; with `--fields`, one `· Name: value` per custom field the copy has a value for follows (below). Use `--limit` (1-100, default: 5) and `--page` (from 1); the printed `Next page:` command repeats `--folder`, `--fields`, `--limit`, the filters and the sort.

- **Sorting.** `--sort label|artist|title|catno|format|rating|added|year` and `--desc` are sent to Discogs (`sort`, `sort_order`), so they order the whole collection, not just a page; Tab completes the keys. An unknown key, or `--desc` without `--sort`, fails with `invalid_argument` before any request.
- **Pattern filters.** `--format`, `--genre`, `--style`, `--year`, `--label`, `--artist` and `--title` keep the records with a matching value: a format name or description (`Vinyl`, `12"`, `LP`), a genre, a style, a label name (any of the record's labels, though the row shows the first), the year, a credited artist's name (a split release matches any of its artists), the release title (without the artist). A value is a pattern that matches one whole value of the record, ignoring case: `--style Tech` matches nothing, `--style techno` matches `Techno`, `--artist miles` needs the full name. `*` matches any run of characters, none included (`--title '*live*'`, `--style '*bop'`, `--year '197*'`); `\` makes the next character literal (`--artist '\*NSYNC'` matches only `*NSYNC`, `\\` is a backslash). `?` and `[` are literal, and a match is not accent-insensitive (`bjork` does not match `Björk`; `bj*rk` does). Single-quote a pattern: unquoted, the shell expands `*` and removes `\`. Several filters must all match; an empty value fails with `invalid_argument`. Collection records carry no country, so there is no `--country`. A whole value also tells formats apart: `--format CD` leaves out a record that is only a `CDr`.
- **`--release-type official|unofficial|all`** filters on Discogs' `Unofficial Release` format description: `unofficial` keeps the releases that carry it, `official` the others, authorized or not, and `all`, the default, is no filter at all. `Partially Unofficial` is another description, so a release with that tag alone counts as official, as it does in `search`. Discogs puts the same tag on bootlegs, counterfeits and pirate copies: it does not establish that a release is a bootleg.
- **`--artist-ref REF`** keeps the records whose release credits that artist, by ref (`@a3857`) or numeric ID (`3857`); both match the same records. It compares artist ids, so a namesake is never kept and a split or a collaboration is kept for each of its artists, where `--artist` matches the credited name. Only the release's own artists count: a collection record carries no track credits, so a compilation credited to Various is not found through an artist on one of its tracks. Anything but one artist ref or ID fails with `invalid_argument` before any request.
- **`--folder NAME`** lists only that folder, named as the rows print it (`Jazz` for `· folder Jazz`), any case, matched against the folder list (`All` is every record, `Uncategorized` the default folder). It is not a filter and takes no pattern: Discogs lists a folder itself, so alone it pages server-side (`--page` works; the scan-only flags `--after` and `--max-requests` fail with `invalid_argument` before any request, see [Flags per noun](#flags-per-noun)) and the header counts the folder's own records (`Collection: me folder=Jazz (page 1, 5 of 7 records)`). With a filter it is the scan below over that folder's pages only. `--sort` and `--desc` are sent to the folder listed. A name that matches no folder fails with `invalid_argument` and lists the folders, as does one that matches two (`Jazz` and `jazz`), after the username and the folder list were read.
- **`--fields`** shows each copy's notes and custom fields by name after the rating: `@r847868 "Nine Inch Nails - The Downward Spiral" 1994 · Nothing Records 92346-2 · CD (Album) · folder Vinyl · added 2024-01-04 · rating 4 · Media Condition: VG+ · Sleeve Condition: VG+ · Notes: Shelf: A2, Position: 3`. Discogs sends a copy's values by field id; the CLI reads your field names (`GET /users/{username}/collection/fields`) once per command, and only with this flag. A field shows only when the copy has a non-empty value, in the order of the field's position in Discogs' list (ties and fields without one by id), not the order of the record's `notes`. A value prints as Discogs sent it, except that a value of a dropdown field that is a Discogs grade name prints as its short code (`Very Good Plus (VG+)` → `VG+`, as in `get inventory` rows); `Generic` and any other dropdown value print as sent, and a free-text value (Notes) is never rewritten, a line break in it reading as a space in the text row. A field id the list does not name prints as `field 9`, and two fields with one name as `Name (field N)`. It is not a filter: no row is dropped for a missing value. It combines with every filter, `--sort`, `--limit`, `--page`, `--after` and `--max-requests`, and fails with `invalid_argument` before any request with `--json --full` (which prints the records as sent, `notes` by field id, so it stays unchanged) and with `--value`.
- **A filter makes it a client-side scan.** Discogs cannot filter a collection, so the CLI reads 100-record pages of it (of the `--folder`, when given) in the requested order and keeps the matches until `--limit` is filled or the collection ends, like the other [client-side scans](#client-side-scans): the header shows `≤N` totals, `--page` is rejected, the `Continue scan:` / `Next page:` command continues with `--after`, `--max-requests N` caps the sends, and a 429 after the first page keeps the rows read so far (a 429 on the first page is the usual `rate_limited` error). Without `--sort` or `--folder`, these are the same requests the `--owned` collection read sends, so a scan after `search` or `get inventory` with `--owned` reuses the pages still cached.
- **Cost.** The username (shared with `--owned`, `get owned`, `get lists` and `get wantlist`), your folder names, your field names with `--fields`, then the listing pages, or the pages a scan reads (counts in [What commands cost](caching-and-budget.md#what-commands-cost)). The username, the folder list and the fields list are read before the listing, in that order, the way `get releases` reads its header first, so `--max-requests` counts them ([what it counts and where it is accepted](caching-and-budget.md#capping-requests-with---max-requests)): `--max-requests 2` on a cold cache spends itself on the username and the folder list and returns an empty capped page (`--max-requests 2 ran out before the scan started`), and `3` adds one page of 100 records; with `--fields` it takes `--max-requests 3` for the empty capped page, whose continuation repeats `--fields`, and `4` reads one page. A cap the username alone spends skips the folder list and the fields list too: no page will be read, so no row needs a folder name or a field name (with `--folder`, the continuation, which repeats `--folder` and `--fields`, resolves it on the next run). While the three are cached they are free, so the continuation's cap goes to pages; under `--fresh` they are sent on every run. `--json --full` names folders by id (`folder_id`) and skips the folder list, unless `--folder` needs it to resolve the name. A 429 on the fields list fails the command with `rate_limited` before any listing request, as one on the folder list does; an unknown or ambiguous `--folder` fails before the fields list is read. Every response is cached for six hours, so a rerun costs nothing once the read completed and its responses are still cached; a scan cut short by `--max-requests` or a 429 sends the pages it did not reach.
- **It takes no ref and needs a user.** `get collection @r847868` fails with `invalid_argument`, as does a flag in a combination [Flags per noun](#flags-per-noun) does not allow (`--after` or `--max-requests` without a filter, for instance). A token or OAuth credentials name a user; a consumer key/secret or no credentials do not, and the command fails with `auth_required` before any request (see [Errors](errors.md#--owned---in-wantlist-get-owned-get-collection-get-lists-and-get-wantlist-need-a-user)). It reads only the authenticated user's own collection: there is no `--user` flag, and the CLI neither adds, moves, rates nor removes records.
- **`--cached`.** The username, the folder list, the fields list (with `--fields`) or a page the cache does not hold fails the command with `cache_miss`.
- **`--json`:** `{"pagination":{...},"results":[{"ref","title","artists","year","label","catno","format","genres","styles","master","folder","added","rating","fields"}]}`, `added` an RFC 3339 timestamp and `rating` omitted when unrated. `artists` (`[{"ref","name"}]`, in credit order), `genres`, `styles` and `master` (the release's master ref, omitted when Discogs sends none or `0`) are release data the text row does not show, read from the same response; each is omitted when empty. `fields` is there only with `--fields`: an object from field name to value (`{"Media Condition":"VG+","Notes":"Shelf A3"}`, the order and the grade codes of the text row, line breaks kept), omitted when the copy has no non-empty value. `--json --full` prints the records as the SDK normalizes them (`CollectionItem`: `id`, `instance_id`, `folder_id`, `date_added`, `rating`, `notes`, `basic_information`). See [JSON output](json-output.md#collection).

#### --value

`get collection --value` prints what your collection is worth, by Discogs' estimate from Marketplace sales, in place of the listing:

```
Collection value (EUR): min 75.50 · median 100.25 · max 250.00
```

- **Currency.** Discogs writes the three amounts as formatted strings (`"€1.250,00"`) and names no currency, and a symbol cannot name one (`$` is USD, CAD, AUD...). So the code comes from your profile's currency (`curr_abbr`), and each amount is printed as a bare number after it, like every price the CLI prints.
- **Reading the amounts.** Whatever stands before the first digit or after the last one (`$`, `€`, `kr`, `CHF `) is the currency symbol and is dropped, unless it holds a sign or parentheses (`-$5.00`, `($5.00)`) or ends in `.` or `,` right before the first digit (`.50`). The decimal separator is the last `.` or `,` when one or two digits follow it; every other `.`, `,`, `'` (or `’`), space, no-break space or narrow no-break space separates thousands, in groups of three after a first group that does not start with 0 (`1,250` and `1.250` both read 1250; `0.250` is rejected). An amount in any other shape, or a profile without a currency code, fails with `bad_response`, naming the field but never its value, and a hint saying the format is unknown: retrying will not help, so report it at https://github.com/jmfontaine/agent-discogs/issues. `--json --full` prints the amounts as Discogs sent them.
- **Cost.** The username (shared with the rest of the command, as for every user noun), your profile for its currency, and the value (counts in [What commands cost](caching-and-budget.md#what-commands-cost)); a rerun costs nothing while its responses are cached.
- **It takes no other flag** ([Flags per noun](#flags-per-noun)). `get collection --value --limit 5`, or any other `get collection` flag with it, fails with `invalid_argument` before any request. Like the listing, it needs a token or OAuth (`auth_required` before any request otherwise), and Discogs serves the value to the collection's owner only.
- **`--json`:** `{"currency":"EUR","minimum":75.5,"median":100.25,"maximum":250.0}`. `--json --full`: `{"currency":"EUR","value":{"maximum":"€250.00","median":"€100.25","minimum":"€75.50"}}`, the SDK's `CollectionValue` record as sent, unparsed. See [JSON output](json-output.md#collection).

#### --count-by

`get collection --count-by KEY` prints how many records you own per value of `KEY`, in place of the listing. `KEY` is `label`, `year`, `decade`, `format`, `genre`, `style` or `artist` (Tab completes it; any other is a usage error, exit 2):

```bash
agent-discogs get collection --count-by artist --top 10
agent-discogs get collection --style Industrial --count-by label
```

```
Collection: me style=Industrial by label (16 of 250 records)

Nothing Records [@l647]: 12
Self-released: 3

1 record has no label
```

- **What is counted.** One count per record, so a release you own twice counts twice, as in the listing. A record counts once for each distinct value it has: a record with two genres counts in both, so the counts can add up to more than the records. `genre` and `style` count each genre and style; `label` and `artist` each distinct label or credited artist, grouped by its id (by name when Discogs sent no id), with its ref after the name (a split release counts for both artists); `format` each format **name** (`Vinyl`, `CD`, `Cassette`; 2×Vinyl counts once, Vinyl plus CD in both; `--format "12\""` still filters by a description); `year` the release's year (the pressing's, as `--year` uses, not the master's); `decade` its decade (`1990s`).
- **Grouping and order.** Values that differ only by case are one group, spelled as in the first record that has it. Counts are ordered largest first, ties by value. A record with no value for the key (no genre, a year of 0 or none) counts nowhere and is reported on a line of its own after the counts: `1 record has no genre`, `3 records have no year` (for `year` and `decade`).
- **`--top N`** (1 or more) keeps the N largest counts and says how many values it left out: `… 38 more values`. Without it every value prints. `--top` needs `--count-by`; `--top 0` fails with `invalid_argument`.
- **Filters** (every filter of the [listing](#collection)) narrow what is counted, at no extra cost: `--style Techno --count-by label` is the labels of your Techno records, and the header says how many records were counted: `Collection: me style=Techno by label (12 of 250 records)`. A kept record counts all of its values: `--artist Miles --count-by artist` also counts the other artists credited on the kept records.
- **`--folder NAME`** counts only that folder: the header names it (`folder=Jazz`) and its counts and total are the folder's. The folder list is read to resolve the name (an unknown or ambiguous one fails with `invalid_argument` before any page), then the folder's own pages.
- **Cost.** It reads the whole collection, unsorted: the username, then its pages (with `--folder`, the folder list first, then that folder's own pages); counts in [What commands cost](caching-and-budget.md#what-commands-cost). These are the pages `--owned` reads, and a filtered `get collection` without `--sort` reads as far as its scan went, so a count after either costs only the pages not cached yet: nothing after a completed `--owned` read or a rerun of a completed count, while the pages are still cached; an `--owned` read that was capped or hit a 429 leaves pages to send. No folder list is read without `--folder`: nothing printed names a folder. `--fresh` sends it all again; `--cached` fails with `cache_miss` when the username or a page is not cached, with nothing sent ([--cached and --fresh](caching-and-budget.md#--cached-and---fresh)).
- **`--max-requests N`** ([what it counts and where it is accepted](caching-and-budget.md#capping-requests-with---max-requests)) stops the read: the counts are those of the records read, a lower bound, and the header says so: `Collection: me by style (200 of 250 records; scan stopped at --max-requests 3 after 200 records)`, or `(--max-requests 1 ran out before the scan started)` with no count when no page was read. JSON flags it with `collection.complete: false` and `stop_reason: "max_requests"`. There is no `Continue scan:` line: rerun, and the pages already read come from the cache.
- **A 429** on the username or the first page is the usual `rate_limited` error. On a later page, the pages read so far are counted, exit 0, and the header says `scan stopped: rate limited, retry in 30s, after 100 records` (`collection.stop_reason: "rate_limited"` and `retry_after` in JSON, flagged incomplete like a capped read).
- **A collection that changed between pages** stops the read the same way, a copy read twice counted once: `scan stopped: the list changed between pages, after 200 records; rerun with --fresh` (`collection.stop_reason: "listing_changed"`; see [Lists that change between pages](caching-and-budget.md#lists-that-change-between-pages)).
- **What it takes.** The flags of the `--count-by` row of [Flags per noun](#flags-per-noun). The read has no page and no order, and there are no rows, so every other flag (`--fields` and `--json --full` included) fails with `invalid_argument` before any request, as `--value` with it does.
- **`--json`:** `{"count_by":"label","records":12,"without_value":0,"distinct":2,"counts":[{"value":"Nothing Records","ref":"@l647","count":9},{"value":"Self-released","count":3}],"collection":{"complete":true,"records_read":250,"total_records":250}}`. See [JSON output](json-output.md#collection).

#### --duplicates

`get collection --duplicates release|master` lists the releases, or the masters, you own more than once, in place of the listing (any other value is a usage error, exit 2):

```bash
agent-discogs get collection --duplicates release
agent-discogs get collection --duplicates master --format Vinyl
```

```
Duplicates: me by master (1 master owned more than once, 3 copies, in 250 records)

@m3719 owned ×3 in 2 releases
  @r847868 "Nine Inch Nails - The Downward Spiral" 1994 · Nothing Records 92346-2 · CD (Album) · owned ×2 · folders Vinyl, To Sell
  @r352665 "Nine Inch Nails - The Downward Spiral" 1994 · … · CD (Album) · owned · folder Vinyl

4 records have no master and are not checked (--duplicates release looks at their copies).
```

- **Groups.** The collection holds one record per copy. `release` groups the records of one release id, `master` the records whose release has the same master (Discogs' `master_id`, `0` or none being no master): two copies of one pressing, or the LP and the CD of an album. A group has at least 2 records. Groups are ordered by copies, most first, then by the position of their first copy in the collection; within a master, releases follow the position of their first copy. A record with no master is in no master group: the last line counts them, and `--duplicates release` finds their duplicates.
- **Rows.** A release is its `get collection` row, from its first copy, without the copy's folder, day added and rating, then `· owned ×N` and the folders its copies are in, each once, in the order of the copies (`· folder Vinyl` for one, `· folders Vinyl, To Sell` for more; `folder 123` for a folder the folder list does not name). A master is `@m3719 owned ×3 in 2 releases`, then one indented row per release. The header counts the groups, their copies and the records checked: `(1 release owned more than once, 2 copies, in 250 records)`, `in 12 of 250 records` under a filter, or `(none in 250 records)`.
- **Filters** (every filter of the [listing](#collection)) choose the records checked, at no extra cost: `--format Vinyl --duplicates master` is the albums you own on vinyl more than once, and a pair of which only one copy passes the filter is no duplicate.
- **`--folder NAME`** checks only that folder's copies: a copy in another folder is no partner. Its folder list is read to resolve the name, also under `--json --full`, then the folder's own pages.
- **`--fields`** adds the first copy's notes and custom fields to its row, as in the listing (`· Media Condition: VG+`), from the fields list, read after the folder list. Not with `--json --full`.
- **Cost.** It reads the whole collection like [`--count-by`](#--count-by): the username, the folder list (to name folders; `--json --full` names them by id and skips it, unless `--folder`), then the collection's pages (counts in [What commands cost](caching-and-budget.md#what-commands-cost)). These are the pages `--owned` reads, shared while they are cached. `--fresh` sends it all again; `--cached` fails with `cache_miss` when anything is not cached, with nothing sent ([--cached and --fresh](caching-and-budget.md#--cached-and---fresh)).
- **`--max-requests N`** ([what it counts and where it is accepted](caching-and-budget.md#capping-requests-with---max-requests)) counts the username and the folder list first (as in the listing), so on a cold cache `--max-requests 2` reads no page and `--max-requests 3` reads one (with `--fields`, 3 and 4; under `--json --full` without `--folder` the folder list is skipped, so 1 and 2). A read it stops, or a 429 after the first page, gives the groups found in the part read: a group shown is real, but it may have more copies, and a release or master not shown may still be owned twice. The header says where it stopped (`(none found so far in 100 of 250 records; scan stopped at --max-requests 3 after 100 records)`, or `(--max-requests 2 ran out before the scan started)`), JSON has `collection.complete: false`, and the last text line is `Copies and groups may be missing: only part of the collection was read.` There is no `Continue scan:` line: rerun, and the pages already read come from the cache. A 429 on the username, the folder list, the fields list or the first page is the usual `rate_limited` error. A collection that changed between pages stops the read the same way, a copy read twice counted once, and the header says `scan stopped: the list changed between pages, after 199 records; rerun with --fresh` (see [Lists that change between pages](caching-and-budget.md#lists-that-change-between-pages)).
- **What it takes.** The flags of the `--duplicates` row of [Flags per noun](#flags-per-noun). The read has no page and no order, so every other flag (`--count-by` and `--value` included) fails with `invalid_argument` before any request.
- **`--json`:** `{"duplicates":"release","groups":[{"ref":"@r847868","title":"Nine Inch Nails - The Downward Spiral",...,"copies":2,"folders":["Vinyl","To Sell"]}],"records":250,"collection":{"complete":true,"records_read":250,"total_records":250}}`. A release entry is the `get collection --json` row of its first copy without `folder`, `added` and `rating`, plus `copies` and `folders`. A master group is `{"ref":"@m3719","copies":3,"releases":[...]}`, one release entry each, and the document adds `without_master`. `--json --full` gives each group as `{"ref","instances":[...]}`, its collection records as the SDK normalizes them. See [JSON output](json-output.md#collection).

#### --distinct

`get collection --distinct release|master` lists each release, or each master, once, in place of the listing, which has one row per copy (any other value is a usage error, exit 2). The filters apply first, so this is the view for "which releases do I own that ...?":

```bash
agent-discogs get collection --distinct release --release-type unofficial --format CD --artist-ref @a3857
agent-discogs get collection --distinct master --style Industrial
```

```
Distinct: me style=Industrial by master (1 master and 1 release with no master in 4 of 250 records)

@r847868 "Nine Inch Nails - The Downward Spiral" 1994 · Nothing Records 92346-2 · CD (Album) → @m3719 · owned ×3 in 2 releases · folders Vinyl, To Sell
@r... "Nine Inch Nails - …" 1995 · … · CD (Unofficial Release) · owned · no master · folder Vinyl
```

- **Groups.** `release` groups the records of one release id, `master` the records whose release has the same master. Every group prints, even one of a single copy, and copies on different pages of the collection are one group. A release with no master (Discogs' `master_id` `0` or none) is never merged with another, whatever its title: it keeps a row of its own, `· no master`, for all of its copies.
- **Rows.** A group is the `get collection` row of its first matching copy, without the copy's folder, day added and rating, then the matching copies (`· owned ×3`) and the folders they are in, as under [`--duplicates`](#--duplicates). By master, the row also names the master (`→ @m3719`) and how many of its releases the copies are (`in 2 releases`), so its ref, year and format are those of one of them. Rows follow the first copy of each group in the collection. The header counts the groups and the records grouped: `(12 releases in 14 of 250 records)`, or `(none in 0 of 250 records)`.
- **It prints every group.** There is no `--limit` and no page, so without a filter the output is about as long as the collection: one row for each release or master. Narrow it with a filter or `--folder`, or use [`--count-by`](#--count-by) for totals.
- **`--folder NAME`, `--fields`, cost, `--max-requests`, a 429 and a collection that changed between pages** work as under [`--duplicates`](#--duplicates), from the same pages. After a read that stopped short, a group shown is real but its copies may be more, and others may be missing: the header says where the read stopped, the last text line is `Copies and groups may be missing: only part of the collection was read.`, and JSON has `collection.complete: false`. After `--max-requests` or, once `retry_after` has passed, a 429, rerun the command without `--fresh`: the pages already read come from the cache. After `the list changed between pages`, rerun it with `--fresh`: the cached pages no longer fit together, and a copy shown may be gone.
- **What it takes.** The flags of the `--distinct` row of [Flags per noun](#flags-per-noun); every other flag (`--count-by`, `--duplicates`, `--random` and `--value` included) fails with `invalid_argument` before any request.
- **`--json`:** `{"distinct":"master","groups":[{"ref":"@r847868",...,"master":"@m3719","copies":3,"folders":["Vinyl","To Sell"],"releases":["@r847868","@r352665"]},{"ref":"@r...",...,"copies":1,"folders":["Vinyl"],"ungrouped":true}],"records":4,"without_master":1,"collection":{"complete":true,"records_read":250,"total_records":250}}`. A release with no master has `"ungrouped":true` and neither `master` nor `releases`. `--json --full` gives each group as `{"ref","instances":[...]}`. See [JSON output](json-output.md#collection).

#### Adding release details to your copies

A collection record holds the artists, labels, formats, genres and styles of its release, not its identifiers, companies, credits or tracklist. Two copies of one pressing share those details, so look up each release once and give the answer to every copy of it. The view to start from, with `--json --full`:

| View | One entry per | What it means for the copies |
|---|---|---|
| `get collection` | copy | Each has its own `instance_id`, and the `id` of its release, which the copies of a pressing share |
| `get collection --distinct release` | release | The records of its copies are under `instances`, so each `ref` is one lookup and no copy is lost |
| `get collection --distinct master` | master, or release without one | The `instances` of a master can be different pressings, whose details differ: one lookup per group would erase that |

A count (`copies`, `records`, [`--count-by`](#--count-by)) says how many copies there are, not which ones, so it never replaces their records. Without `--full`, no row has an `instance_id`.

1. **Read the copies.** One file holds every copy, grouped by release (`umask 077` first makes the new files readable by you alone):

   ```bash
   agent-discogs get collection --distinct release --json --full > copies.json
   ```

   It is the whole collection only when `collection.complete` is `true`. After a read that stopped short, more copies and releases may be missing: do what [`--distinct`](#--distinct) says to finish it. A record whose `instance_id` is `null` is still a copy, one that you cannot recognize in a later read: step 3 flags it, and nothing should merge it with another. With every page of `get collection --json --full` at hand, no second read is needed: look up each different `id` once (`847868` is `@r847868`). Those pages have `results`, not `groups`, so the command of step 3 does not read them: give each row the record whose `ref` is `@r` and its `id`. They are the whole collection only when the rows add up to `pagination.total_items`.

2. **Look up each release once.** `jq -r '.groups[].ref' copies.json` lists the refs. Leave out those whose details you have, and name with [`--include`](#release) only the parts you lack (without `-c`, the tracklist comes too):

   ```bash
   agent-discogs get release @r847868 @r352665 -c --include identifiers --jsonl --max-requests 50 >> details.jsonl
   ```

   `>>` keeps the records of earlier runs. Delete `details.jsonl` first when you want other parts, or newer details, which also take [`--fresh`](caching-and-budget.md#--cached-and---fresh). When no ref is left to look up, skip this command, and run `touch details.jsonl` if that file does not exist yet.

3. **Give the details to every copy**, with [jq](https://jqlang.org/) 1.6 or later. `detail` is the [record](json-output.md#json-lines---jsonl) of the copy's release, a `result` before any other, and `identified` is `false` without an `instance_id`:

   ```bash
   jq -n --slurpfile copies copies.json --slurpfile details details.jsonl '
     ($details | sort_by(.kind == "result") | map(select(.ref) | {(.ref): .}) | add) as $read
     | $copies[0]
     | {collection, copies: [
         .groups[]
         | ($read[.ref] // {kind: "not read"}) as $detail
         | .instances[]
         | . + {identified: (.instance_id != null), $detail}
       ]}' > collection.json
   ```

Every copy is in `collection.json`, whatever became of its lookup. Only a `detail.kind` of `result` holds details. `error` is a lookup that failed, `incomplete` one that the cap or Ctrl+C prevented (`stop_reason` says which), and `not read` one that never started, also when the whole command failed. Report those as missing, not as a release with nothing to show. To go on, list the releases that still lack a `result`, each once however many copies you have:

```bash
jq -r '[.copies[] | select(.detail.kind != "result") | "@r\(.id)"] | unique[]' collection.json
```

Run step 2 again for those refs, without the ones whose error says [`"retryable": false`](errors.md#whether-a-retry-can-help), then step 3. No output means that every copy in the file has its details.

- **Cost.** Step 1 reads the username and the whole collection, without the folder list. What step 2 costs depends on the number of releases, not of copies, and a release in the cache is free. Step 3 sends nothing. The counts are in [What commands cost](caching-and-budget.md#what-commands-cost).
- **Two commands, two caps.** [`--max-requests`](caching-and-budget.md#capping-requests-with---max-requests) covers one command. Step 1 takes one too, and its requests do not count toward that of step 2. For a list longer than a minute's budget, see [Resuming a run](json-output.md#resuming-a-run---resume).
- **The files are yours alone.** They hold your notes and what you own: keep them private, and read [Responsible use](responsible-use.md) before you store API data for long.

Agents have the same workflow as task [B12](../src/agent_discogs/skills/collection/SKILL.md#b12-mirror-my-collection-into-another-tool) of `agent-discogs skills get collection`.

#### --random

`get collection --random [N]` prints N records drawn at random from your collection, in place of the listing. `N` is 1 to 100 and optional (`--random` alone is 1; `--random --json` is one record as JSON):

```bash
agent-discogs get collection --random
agent-discogs get collection --random 3 --genre Jazz --format Vinyl
```

```
Collection: me random 3 (3 of 250 records)

@r847868 "Nine Inch Nails - The Downward Spiral" 1994 · Nothing Records 92346-2 · CD (Album) · folder Vinyl · added 2024-01-04 · rating 4
...
```

- **The draw.** N distinct records, one per copy as in the listing (a release owned twice has twice the chance), drawn uniformly and printed in collection order, as `get collection` rows. When fewer than N records qualify, all of them print (`(10 of 10 records)`). Nothing is stored between runs, so a rerun draws again; there is no seed.
- **Unfiltered**, it reads only the pages it needs: the username, the folder list (not under `--json --full`), page 1 at 100 records (which gives the total), then each other page that holds a pick, once, in ascending order, so the count depends on how many pages the picks fall on (in [What commands cost](caching-and-budget.md#what-commands-cost)). These are the pages `--owned` and the filtered scans read, so a draw after them costs only the folder list. A 429 on any page fails the command with `rate_limited` and prints nothing: a draw from part of the collection would not be uniform. Under `--cached`, a page the draw needs and the cache lacks fails with `cache_miss`. A page holding fewer records than page 1's total puts on it (the collection shrank after page 1 was cached, say) fails with `collection_changed` and prints no record, since a draw from the new size would mix two collections: `The collection changed during the draw: page 1 counted 250 records, but page 3 holds 0 of the 50 it should.`, with the hint to rerun with `--fresh`.
- **Filtered** (any filter of the [listing](#collection)): the matches are known only after the whole collection is read, so it reads it all, at the cost of [`--duplicates`](#--duplicates) (see [What commands cost](caching-and-budget.md#what-commands-cost)), and draws from the records kept: `Collection: me style=Techno random 2 (2 of 12 matching records)`, or `(0 of 0 matching records)` and no row when nothing matches.
- **`--max-requests N`** is accepted with a filter only: an unfiltered draw has nothing to cap ([where it is accepted](caching-and-budget.md#capping-requests-with---max-requests)). It counts the username and the folder list first. A scan it stops, or a 429 after the first page, draws from the records kept so far, and the header says so: `(1 of 4 matching records; scan stopped at --max-requests 3 after 100 records)`. A cap spent before the first page draws nothing: `(--max-requests 2 ran out before the scan started)`. A 429 on the username, the folder list or the fields list is the usual `rate_limited` error. A collection that changed between pages stops the read too, and the draw is from the records kept so far (`scan stopped: the list changed between pages, ...; rerun with --fresh`; see [Lists that change between pages](caching-and-budget.md#lists-that-change-between-pages)).
- **`--folder NAME`** draws from that folder only, reading the folder list to resolve the name (also under `--json --full`) and then the folder's own pages; alone it is the unfiltered draw. **`--fields`** adds each row's notes and custom fields, read from the fields list after the folder list.
- **What it takes.** The flags of the `--random` row of [Flags per noun](#flags-per-noun): there is no `--limit` (N is the count) and no page or order, so each other flag fails with `invalid_argument` before any request, as does N outside 1-100 (`--random must be between 1 and 100 (0 given).`). A ref after `--random` is read as N: `get collection --random @r847868` is a usage error (exit 2).
- **`--json`:** `{"random":{"requested":3,"population":250},"results":[...]}`, `results` holding the `get collection --json` rows (`--json --full`: the records as the SDK normalizes them) and `population` the records drawn from (the collection's size, or the matches). A filtered draw adds the `collection` object of `--count-by`. There is no `pagination`. See [JSON output](json-output.md#collection).

### wantlist

`get wantlist` lists your own Discogs wantlist, five wants a page by default:

```
Wantlist: me (page 1, 5 of 150 wants)

@r847868 "Nine Inch Nails - The Downward Spiral" 1994 · Nothing Records 92346-2 · CD (Album) · notes: Sealed only
...

Next page: agent-discogs get wantlist --page 2
```

Each row is the ref, `artist - title` (just the artist when Discogs sent no title), year, label and catalog number, format, and `· notes: ...` when you wrote notes on the want. Use `--limit` (1-100, default: 5) and `--page` (from 1); the printed `Next page:` command repeats `--limit`.

- **It takes no ref and needs a user.** `get wantlist @r847868` fails with `invalid_argument`. A token or OAuth credentials name a user; a consumer key/secret or no credentials do not, and the command fails with `auth_required` before any request (see [Errors](errors.md#--owned---in-wantlist-get-owned-get-collection-get-lists-and-get-wantlist-need-a-user)). It reads only the authenticated user's own wantlist: there is no `--user` flag, and the CLI neither adds nor removes wants.
- **Cost.** The username (shared with `--owned`, `get owned`, `get collection` and `get lists`, cached for six hours), then the pages (counts in [What commands cost](caching-and-budget.md#what-commands-cost)); a rerun costs nothing while its responses are cached.
- **`--json`:** `{"pagination":{...},"results":[{"ref","title","year","label","catno","format","notes","rating"}]}`, with `notes` and `rating` omitted when empty (`rating` `0` is unrated). `--json --full` prints the wants as the SDK normalizes them (`id`, `basic_information`, `notes`, `rating`, `resource_url`). See [JSON output](json-output.md#wantlist).

#### --for-sale

`--for-sale` keeps only the wants that have copies on the Marketplace right now, and adds the count and the lowest asking price to each row:

```bash
agent-discogs get wantlist --for-sale --max-requests 60
agent-discogs get wantlist --for-sale --max-price 20 --currency EUR --max-requests 60
```

```
Wantlist: me for sale max-price=20 currency=EUR (page 1, 2 of ≤10 wants)

@r847868 "Nine Inch Nails - The Downward Spiral" 1994 · Nothing Records 92346-2 · CD (Album) · notes: Sealed only · for sale: 3 from EUR 12.50
...
```

The row ends in `· for sale: 3 from EUR 12.50`, or `· for sale: 3` when Discogs gives no price. `--limit` is how many for-sale wants to collect (default: 5).

- **Filtering rules.** A want is kept when Discogs reports at least one copy for sale and has not blocked the release from sale (`blocked_from_sale`). With `--max-price AMOUNT`, its lowest price must also be at most `AMOUNT`: a want priced exactly `AMOUNT` is kept, and one with copies but no lowest price is dropped.
- **`--currency CODE`** is one of `USD`, `GBP`, `EUR`, `CAD`, `AUD`, `JPY`, `CHF`, `MXN`, `BRL`, `NZD`, `SEK`, `ZAR` (any case, sent uppercase; Tab completes it) and is sent with every stats request, so the prices shown and `--max-price` are in that currency. Without it Discogs prices in your account's buyer currency, and every price names it (`USD 12.50` in text, `market.currency` in JSON). **`--max-price` needs `--currency`**: the threshold is a bare number, so the CLI makes you name its currency instead of assuming the account's.
- **Misplaced flags and bad values** fail with `invalid_argument` before any request: see [Flags per noun](#flags-per-noun) for the flags that need `--for-sale` and [Errors](errors.md#get-wantlist-argument-errors) for the messages. `--page` is one of them: a `--for-sale` scan continues by cursor, see below.
- **Cost.** A client-side scan: beyond the wants pages, each want checked needs its Marketplace stats (`GET /marketplace/stats/{id}`, cached for six hours). With no default cap, a sparse match over a long wantlist runs for many minutes, so **pass `--max-requests`** (60 is one minute of budget); the counts are in [What commands cost](caching-and-budget.md#what-commands-cost).
- **`--max-requests N`** ([what it counts and why 3 is the minimum](caching-and-budget.md#capping-requests-with---max-requests)) is checked before each want, so a scan can stop in the middle of a page. A wants page is asked for only while at least 2 sends remain after the sends so far (the page and one want's stats), so the cap never spends its last send on a page none of whose wants could be checked: when it runs out at a page boundary, the scan stops with the boundary cursor without reading the next page. Even under `--fresh` the minimum cap checks one want per run. It ends in `Continue scan: agent-discogs get wantlist --for-sale --max-requests N --after P:R`, and the header says `scan stopped at --max-requests N`. The cursor names the first want not yet checked, so the continuation starts there and never checks a want twice; cache hits are free, so a rerun re-reads at no cost the wants whose stats are still cached.
- **A 429** on any stats request ends the scan with the rows matched so far (exit 0), a header saying `scan stopped: rate limited, retry in 30s`, and a `Continue scan:` from the want the 429 answered. A 429 on the username or the first wants page is the usual `rate_limited` error. A want whose stats were not read is never reported as not for sale. Any other error on a stats request fails the command.
- **`--cached`.** The username or a wants page the cache does not hold fails the command with `cache_miss`; a want whose stats are not cached becomes a row carrying its own `cache_miss` error and counts toward `--limit`, and the command exits 1. The rules are in [--cached and --fresh](caching-and-budget.md#--cached-and---fresh).
- **Freshness.** Stats are cached for six hours, so a copy listed since may be missing and one sold since may still count; put `--max-age 10m` before the command when recent Marketplace numbers matter ([Limiting age with --max-age](caching-and-budget.md#limiting-age-with---max-age)).
- **`--json`:** each kept row adds `market`, and the pagination object is the filtered-scan envelope. See [JSON output](json-output.md#wantlist).

**What it cannot filter.** Condition, sleeve condition, seller location and shipping cost are not available: the Discogs API has no endpoint that lists the copies for sale of a release, only its Marketplace stats, which are the number of copies and one lowest price across all conditions and locations. To compare copies, open the release's Marketplace page on the Discogs website.

### inventory

`get inventory <username>` browses one seller's Marketplace listings (`GET /users/{username}/inventory`), five a page by default. It takes a Discogs username where the other nouns take a ref:

```bash
agent-discogs get inventory redscroll
agent-discogs get inventory redscroll --sort price --limit 20
agent-discogs get inventory redscroll --condition NM --max-price 30 --currency USD --max-requests 20
agent-discogs get inventory redscroll --in-wantlist --condition VG+ --max-requests 60
```

```
Inventory: redscroll condition≥NM (page 1, 5 of ≤300 listings)

@r847868 "Nine Inch Nails - The Downward Spiral" · CD, Album · NM/VG+ · USD 12.50 · ships from Germany · listed 2024-09-18
...

Next page: agent-discogs get inventory redscroll --condition NM --after 2:6
```

Each row is the release ref, `"Artist - Title"`, `· format`, the grades as `· MEDIA/SLEEVE` short codes (`NM/VG+`), the price with its ISO code (`· USD 12.50`), `· ships from Germany`, `· listed 2024-09-18` (the day as Discogs sends it, which is US Pacific time, not the seller's) and, for a listing that is not For Sale, its status as Discogs sends it (`· Draft`, `· Expired`, `· Sold`, ...). Discogs sends such listings only to their seller, so they appear when you browse your own inventory; a For Sale listing, or one with no status, shows none. A sleeve that is no grade (Generic, Not Graded, No Cover) prints as sent (`M/Not Graded`); with no sleeve sent only the media code shows, and a sleeve with no media grade reads `?/VG+`. Anything Discogs did not send is left out. A listing with no release id starts `listing 3254229818` where the ref would be. Without a filter the header reads `Inventory: redscroll (page 1, 5 of 300 listings)` and the footer is `Next page: ... --page 2`.

- **It takes exactly one username.** Two usernames fail with `invalid_argument` (`get inventory takes exactly one username (2 given).`), none is a usage error (exit 2), and a blank one is `invalid_argument`. A username starting with `-` goes after `--` (`get inventory -- -name`); the printed `Next page:` command puts it there itself. A username Discogs does not know fails with `not_found`, and its hint says to check the username (see [Errors](errors.md#a-seller-discogs-does-not-know)).
- **No user needed.** Discogs shows anyone a seller's For Sale listings (an owner sees every status; the CLI sends no status filter), so `get inventory` alone works with any credentials, a consumer key/secret included, and sends no identity request. Only `--in-wantlist` and `--owned` need a user (see [Errors](errors.md#--owned---in-wantlist-get-owned-get-collection-get-lists-and-get-wantlist-need-a-user)).
- **Paging and sorting.** `--limit` (1-100, default: 5) and `--page` (from 1) page server-side; `--sort listed|price|item|artist|label|catno` and `--desc` are sent to Discogs (`sort`, `sort_order`), so they order the whole inventory, not just a page; Tab completes the keys. An unknown key, or `--desc` without `--sort`, fails with `invalid_argument` before any request.
- **`--owned`** marks each row with your copies of the listing's release (see [Marking rows with --owned](#marking-rows-with---owned)): its cost is the collection read, after the inventory page.
- **Cost.** A filter makes it a client-side scan (counts in [What commands cost](caching-and-budget.md#what-commands-cost)). `--in-wantlist` adds the wantlist read (an empty wantlist then replaces the scan with one inventory page, see below), and `--owned` adds the collection read. A large inventory takes many requests to scan, so **pass `--max-requests` with any filter** (60 is one minute of budget). Every response is cached for six hours.
- **`--max-requests N`** caps the scan and the `--in-wantlist` and `--owned` reads together; what it counts and where `get inventory` accepts it is in [Capping requests](caching-and-budget.md#capping-requests-with---max-requests). A capped scan ends in the usual `Continue scan:` command, and a cap that runs out in the `--in-wantlist` read is described [below](#--in-wantlist).
- **`--cached`.** The username, a wants page or an inventory page the cache does not hold fails the command with `cache_miss`, as for any other scan.
- **`--json`:** `{"pagination":{...},"results":[{"listing","ref","title","format","condition","sleeve","price","currency","ships_from","listed","status","url"}]}`; `listing` is the listing id, `ref` the release's, `price` a number with its `currency` code, `listed` an RFC 3339 timestamp, `status` the listing's status (`For Sale` included), `url` the listing's page, and empty fields are omitted. `--json --full` prints the SDK's `Listing` records. See [JSON output](json-output.md#inventory).

#### Filters

`--condition`, `--sleeve`, `--ships-from`, `--max-price` and `--in-wantlist` keep the listings that match every filter given. Discogs cannot filter a seller's inventory, so any of them makes it a client-side scan, like the other [client-side scans](#client-side-scans): the CLI reads 100-listing pages in the requested order and keeps the matches until `--limit` is filled or the inventory ends. The header shows `≤N` totals and the filters (`Inventory: redscroll in wantlist condition≥NM sleeve≥G ships-from=France max-price=45.5 currency=EUR`, each grade shown as the minimum it is), `--page` is rejected, the `Continue scan:` / `Next page:` command continues with `--after` and repeats the filters, `--sort`, `--desc` and `--in-wantlist`, `--max-requests N` caps the sends, and a 429 after the first page keeps the rows matched so far (`stop_reason: "rate_limited"`, `retry_after`; a 429 on the first page is the usual `rate_limited` error).

- **`--condition GRADE`** is the minimum media grade, on the Discogs scale from Mint to Poor: `M` > `NM` > `VG+` > `VG` > `G+` > `G` > `F` > `P`. Give the short code or the full name (`Very Good Plus (VG+)`), in any case; Tab completes the codes. Any other value fails with `invalid_argument` before any request (`--condition must be a Discogs grade: M, NM, VG+, VG, G+, G, F or P, or its full name such as 'Very Good Plus (VG+)' (any case; 'mint-' given).`).
- **`--sleeve GRADE`** is the minimum sleeve grade, same scale and spelling. A Generic, Not Graded or No Cover sleeve fails any `--sleeve`.
- **`--ships-from COUNTRY`** matches the listing's ships-from country exactly, in any case: `germany` matches `Germany`, `Germ` does not. A blank value fails with `invalid_argument`.
- **`--max-price AMOUNT --currency CODE`** keeps the listings priced in `CODE` at `AMOUNT` or less (exactly `AMOUNT` is kept; a listing with no price is dropped). `CODE` is one of `USD`, `GBP`, `EUR`, `CAD`, `AUD`, `JPY`, `CHF`, `MXN`, `BRL`, `NZD`, `SEK`, `ZAR` (any case; Tab completes it), and here it is matched client-side against each listing's price currency and **never sent to Discogs**, unlike `get wantlist --for-sale`, where it is sent as `curr_abbr` and prices the stats. A listing priced in another currency is dropped and counted: the header says `N listings in other currencies skipped` (`1 listing in another currency skipped`) and `--json` has `pagination.skipped_currency` (present whenever `--max-price` is given, 0 included). The count covers the listings that passed every other filter, in the part scanned by this run. Each flag needs the other on `get inventory` (`invalid_argument` otherwise), and an unknown code or a negative or non-finite amount fails too (a value that is not a number, such as `abc`, is click's usage error, exit 2). Discogs reports a seller's `price` in the seller's own currency (USD for one seller, EUR for another, whatever the credentials), so pick the `--currency` of the seller, and expect skipped counts for a seller who prices in another currency.

#### --in-wantlist

`--in-wantlist` keeps the listings whose release is on your wantlist. Before scanning it reads your whole wantlist once: the username (shared with `--owned`, `get wantlist` and the other user nouns, cached for six hours), then your wants (counts in [What commands cost](caching-and-budget.md#what-commands-cost)), through the same scan machinery, so `--max-requests` counts those sends and a 429 stops the read.

- **It needs a user.** A token or OAuth credentials name one; a consumer key/secret or no credentials do not, and the command fails with `auth_required` before any request (the message names `--in-wantlist`).
- **A listing is kept only against the complete wantlist.** When the read stops short (the cap, a 429, a 429 on the username included, or a [wantlist that changed between pages](caching-and-budget.md#lists-that-change-between-pages), whose header reads `(a list read before the scan changed between pages; rerun with --fresh)` and which prints no `Continue scan:`, as continuing would replay the same cached wants) no inventory page is scanned, and the command prints an empty capped page, exit 0. The header reads `Inventory: redscroll in wantlist (--max-requests 2 ran out before the scan started)` or `(rate limited before the scan started, retry in 30s)`, then `Wantlist: the read stopped at --max-requests 2 (100 of 150 wants read), so no listing was scanned: a listing is kept only against the whole wantlist.` (under `--fresh` it adds that `--fresh` reads the wantlist again on every run, so the continuation needs a higher `--max-requests`), and, after the cap or a 429, a `Continue scan:` command. Pasting it works: the wants already read are cached and free.
- **A read that spends the cap whole.** When the wantlist read completes but leaves no send for the first inventory page, the command prints the same empty capped page, with no `Wantlist:` line, and its `Continue scan:` command reads on from there: the username and the wants are cached. Under `--fresh` nothing is cached, so that command would spend the same requests on the same reads again; the header says so: `Inventory: redscroll in wantlist (--max-requests 2 ran out before the scan started; --fresh reads the username and the whole wantlist again on every run, so continue with a higher --max-requests, or without --fresh, which caches them for the runs after)`. The printed command keeps the cap given; the CLI never raises it.
- **An empty wantlist is not scanned against.** When the read completes and holds no release, no listing can match, so the command reads only the inventory page the scan would start on (page 1, or the page `--after` names; 100 listings, with `--sort` and `--desc`), for its totals, after the username and the wants page, whatever the seller's size (cost in [What commands cost](caching-and-budget.md#what-commands-cost)). The output is the one a full scan gives: `Inventory: redscroll in wantlist (page 1, 0 of ≤300 listings)` with no `Continue scan:`, and in JSON `results: []`, `capped: false`, `next_cursor: null` and the `wantlist` `{"complete":true,"wants_read":0,"total_wants":0}`. With `--max-requests`, that page is read only while one send remains; otherwise it is the empty capped page above (`--max-requests 2 ran out before the scan started`, with the cursor asked for). A 429 on that page is the usual `rate_limited` error, and under `--cached` it fails with `cache_miss` when not cached.
- **`--json`:** a top-level `wantlist` object, `{"complete":true,"wants_read":150,"total_wants":150}` after a full read, or `{"complete":false,"wants_read":100,"total_wants":150,"stop_reason":"max_requests"}` (plus `retry_after` on a 429) when it stopped, in which case `results` is `[]` and `pagination` is `{page, total_items: null, total_pages: null, filtered: true, capped: true, next_cursor: "1:0", stop_reason}`, the cursor being the one asked for. With `--owned` and a stopped read there is no collection read, since there are no rows.

**What it cannot do.** No command finds every seller of one release: the Discogs API has no such endpoint, so `get inventory` browses a seller you already know, and `price @r...` and `get wantlist --for-sale` give a count and a lowest price per release only. It cannot block, favorite or rate sellers, work with carts, offers or purchases, or edit your own listings. A listing's shipping cost is not shown: Discogs sends an empty shipping price on listings.

### lists and list

`get lists` lists your own Discogs lists, private ones included, five a page by default, each row ending in the command that opens the list:

```
Lists: me (page 1, 5 of 7 lists)

123 "Pressings" · private · changed 2016-06-02 → get list 123
...

Next page: agent-discogs get lists --page 2
```

Each row is the list id, its name, `public` or `private`, and `changed` with the UTC day it last changed. Discogs sends no item count with a list here. Use `--limit` (1-100, default: 5) and `--page` (from 1); the printed `Next page:` command repeats `--limit`.

- **It takes no ref and needs a user.** `get lists 123` fails with `invalid_argument`. Under the `consumer` or `none` auth modes the command fails with `auth_required` before any request (see [Errors](errors.md#--owned---in-wantlist-get-owned-get-collection-get-lists-and-get-wantlist-need-a-user)). It reads only the authenticated user's own lists: there is no `--user` flag.
- **Cost.** The username (shared with `--owned`, `get owned`, `get collection` and `get wantlist`, cached for six hours), then the pages (counts in [What commands cost](caching-and-budget.md#what-commands-cost)).
- **`--json`:** `{"pagination":{...},"results":[{"id","name","description","public","added","changed","url"}]}`; `public` is kept when `false`, `added` and `changed` are RFC 3339 timestamps, and `description` has its markup converted. `--json --full` prints the lists as the SDK normalizes them. See [JSON output](json-output.md#lists).

`get list <id> [<id>...]` prints a list: its name, `public` or `private`, its whole description (markup converted, never cut, its line breaks kept), then one row per item, the item's ref and title, with its comment when set:

```
List: 123 "Pressings" · private
Description: The best pressings of @a3857.

@r847868 "Nine Inch Nails - The Downward Spiral" · comment: check the matrix
@m3719 "Nine Inch Nails - The Downward Spiral"
@a3857 "Nine Inch Nails" · comment: the band
@l647 "Nothing Records"
```

- **A list id is a plain number.** Lists have no ref prefix (`@l` is a label), so `get list @r123` fails with `invalid_argument` before any request. Take the id from `get lists` or from the list's address on discogs.com.
- **Items.** An item's ref follows its type: `@r` release, `@m` master, `@a` artist, `@l` label. An item of any other type keeps its title and comment, with `id 123 [type]` in place of a ref, as a search row does. A comment prints on its row as written, Discogs markup included (only the description is converted): line breaks become spaces and control characters print as escapes; `--json` keeps it exactly as sent.
- **No user needed.** A public list reads with any credentials, a consumer key/secret included. A private list reads only for its owner; someone else's fails with the error its status maps to (`not_found`, `auth_required` or `forbidden`).
- **Cost.** Discogs sends every item of a list in one response, whatever its length ([What commands cost](caching-and-budget.md#what-commands-cost)).
- **Several ids** run in sequence like the refs of any `get` noun (one block each, exit 1 if any failed; see [Several refs](#several-refs)).
- **`--json`:** `{"id","name","description","public","url","items":[{"ref","title","comment"}]}`; an item of another type has `id` and `type` instead of `ref`. `--json --full` prints the list as the SDK normalizes it (`items` with `display_title`, `uri`, `resource_url`, `image_url`). See [JSON output](json-output.md#lists).

"What is on my list X?" is `get lists` to find its id, then `get list <id>`.

### releases and versions

Paginated nouns (`releases`, `versions`) support `--limit` (1-100, default: 5) and `--page` (from 1); `releases --role` and `versions --release-type official` filter client-side and continue via the printed `--after` cursor instead. The other flags each takes are in [Flags per noun](#flags-per-noun).

`releases` takes an artist ref (discography, which `--role` filters and `--sort` orders) or a label ref (catalogue; the API offers no filters or sorting there, so `--year` on a label is a client-side scan that continues via the printed `--after` cursor).

`versions` filters and sorts on the Discogs side: `--country`, `--format`, `--label`, `--year`, `--sort` (with `--desc`) and `--release-type all` or `unofficial` (without `--format`) are sent to Discogs. `--release-type official`, and `unofficial` with `--format`, run as a client-side scan (see [--release-type](#--release-type)).

A master is a group of related releases, not a complete discography: an edition can be missing from it, or have no master, and then `get versions` cannot list it (`search release` can). `get master` shows the tracklist of one version, its `Main release:`; the others can have other tracks (`tracks @r...`). `--sort released` orders the versions by the date Discogs lists, which narrows the candidates for an original pressing but does not choose one: rows can share the earliest date, and a row with no year is undated, not late. `--year` and `--country` hide the candidates that are undated, misdated or from another market. The `pressings` skill (`agent-discogs skills get pressings`) has the steps.

A blank value (empty, or only spaces) of `--role`, `--year`, `--country`, `--format`, `--label` or `--sort` is `invalid_argument` before any request, rather than dropped: `--year needs a year, such as 1999 ('' given).`; a blank `--sort` gets the unknown-key message (`--sort '' is not valid for 'get releases'. Keys: year, title, format.`).

Each row of `versions` and of both `releases` listings ends in Discogs' community counts, `· have N · want N` (how many Discogs users own the release and how many want it), before the `--owned` mark. They come with the listing page, so they cost no request and need no user (`--json`: `have`, `want`). A count Discogs did not send is left out; `0` is shown.

```
@r847868 1994 US · Nothing Records 92346-2 · CD, Album · have 7,544 · want 1,113
```

On an artist's discography a master row shows the counts Discogs sends for the master; Discogs does not document how it derives them, and the CLI shows them as sent.

#### Repeated rows in a label catalogue

Discogs sends some rows of a label catalogue twice (or three times) in a row, identical in every field: on Blue Note, about one row in five. `get releases @l...` drops a row equal to the row Discogs sent just before it, so a run of equal rows shows once, and says how many it dropped in the header:

```
Releases on @l281 "Blue Note" (page 1, 2 of 40,221 results; 1 repeated row dropped)
```

- **Server-side pages** (`--page`, the default): the rule applies to the one page Discogs returned, so a page can show fewer rows than `--limit`. The total is Discogs' own and still counts the repeats; `Next page:` is `--page N+1`, and dropping a row costs no request.
- **The `--year` scan** drops a repeat as it reads, comparing each row with the row before it in the listing, whatever its year, so the page still fills with `--limit` distinct matches. The note counts the dropped repeats of matching rows; the cursor names the next row to scan and the cost is the scan's ([What commands cost](caching-and-budget.md#what-commands-cost)), as without repeats.
- A release listed twice with a different catalogue number or format is two rows, and both stay, next to each other or pages apart. To count releases, group the rows of every page by ref; `--owned` marks each of these rows with the same copies, so count them once. Artist discographies are not affected: a release on several rows there carries a different `role` on each.
- Only a repeat within one page is seen: when the two rows of a pair fall on either side of a page break, the next page starts with the last row of the page before (about one page in five at the default `--limit 5`; `--limit 100` nearly always avoids it). A `--year` page that fills on the first of two equal rows likewise leaves the second to start the next page.

Under `--json`, `pagination` adds `duplicates_dropped` when the page dropped any row (see [Pagination](json-output.md#pagination)). `--owned` marks the rows that remain.

#### --release-type

`get versions @m... --release-type official|unofficial|all` filters on the format description "Unofficial Release", which Discogs gives bootlegs, counterfeits and pirate copies alike, the same rule `search --release-type` uses. A version row's format lists its descriptions (`LP, Album, Unofficial Release`), and the match is on the whole description, so a version tagged only "Partially Unofficial" counts as official, as does any version nobody tagged: `official` verifies no authorization.

- **`all` is the default**, unlike `search`, whose default is `official`: without the flag, `get versions` lists every version, unofficial pressings included, with server-side pages. The bootleg and counterfeit checks need to see them.
- **`unofficial`** is filtered by Discogs itself (`format=Unofficial Release`), so it shows an exact total and pages with `--page`. With `--format` it is a client-side scan instead, as on `search`, because the Unofficial Release filter is a `format` filter too.
- **`official`** drops the unofficial versions in a client-side scan, like `get releases --role`: it reads 100-row pages until `--limit` versions are kept or the list ends, shows the total as an upper bound (`≤N`), continues with the printed `--after` cursor (`--page` fails with `invalid_argument`), takes `--max-requests N`, and keeps the rows read so far when Discogs answers 429 after the first page (see [Client-side scans](#client-side-scans)). As text, the header's master title is read before the scan, so `--max-requests` counts it.

```bash
agent-discogs get versions @m3719 --release-type official --limit 5 --json
agent-discogs get versions @m3719 --release-type unofficial --country UK
```

`releases` and `versions` also take `--owned`, which marks each release row with your own copies, and `--wanted`, which marks it with your wantlist: see [Marking rows with --owned](#marking-rows-with---owned) and [Marking rows with --wanted](#marking-rows-with---wanted).

#### --market

`get versions @m... --market` ends each pressing's row with its Marketplace numbers, the count for sale and the lowest asking price, as `get stats` and `get wantlist --for-sale` print them, after the `--owned` and `--wanted` marks:

```
Versions of @m3719 "The Downward Spiral" (page 1, 2 of 182 versions)

@r847868 1994 US · Nothing Records 92346-2 · CD, Album · have 7,621 · want 1,354 · for sale: 45 from EUR 0.79
@r352665 2004 US · Interscope Records B0003739-36 · Album, Deluxe Edition, Remastered · have 1,978 · want 735 · for sale: 9 from EUR 71.20
```

A version row carries no market data, so the CLI asks Discogs for the stats of each row shown (`GET /marketplace/stats/{id}`, cached for six hours) after the listing, on top of the listing's own cost; the counts for a server-side page, a `--release-type` scan and a release ref are in [What commands cost](caching-and-budget.md#what-commands-cost). `--limit 20 --market` prices the first 20; a rerun costs nothing once every row's lookup has run and is still cached, and after a partial read (`--max-requests`, a 429) it sends only the rows not read yet. `--fresh` sends them all again. No user is needed: any credentials do, a consumer key/secret included.

- **Currency**: each price carries the code Discogs priced it in, the account's buyer currency (USD when the credentials name no account, such as a consumer key/secret) unless `--currency CODE` asks for another; `--currency` goes on every stats request and is accepted on `get versions` only with `--market` (`--currency needs --market with get versions.`). A cache entry is per URL, so rows read in one currency are not reused for another.
- **Nothing for sale**: Discogs sends `null` counts for a release with nothing for sale and for one blocked from sale; both print `· for sale: 0`. A count with no price prints `· for sale: 3`, with no `from`.
- **`--max-requests N`** ([what it counts and where it is accepted](caching-and-budget.md#capping-requests-with---max-requests)): the text header and the listing page count first, and the rows not reached are left unchecked: `"market": null` and `market_read` `{"complete": false, "rows_read": 3, "rows": 5, "stop_reason": "max_requests"}` in JSON, and a note before the footer in text: `Market: the lookups stopped at --max-requests 4 (2 of 5 rows checked): rows without "for sale:" were not checked.` On a cold cache a 5-row page with `--max-requests 4` sends the page and 3 lookups with `--json`, the header, the page and 2 lookups as text; `--max-requests 1` sends the page alone with `--json`, and the header alone as text (no row prints). Under a `--release-type` scan the cap is shared: the lookups get what the scan leaves. The command then ends as [Several refs](#several-refs) says.
- **429**: a 429 on a lookup stops the lookups and keeps the rows read, with the note `Market: a lookup was rate limited, retry in 30s (2 of 5 rows checked): ...`, exit 0 (`market_read.stop_reason: "rate_limited"` with `retry_after` under `--json`); a rerun after the wait sends only the lookups of the rows not reached. When a `--release-type` scan was itself stopped by a 429 after its first page, no lookup is sent: every row prints unchecked under `Market: the listing was rate limited, ...`, with the scan's `retry_after`. A 429 on the first listing page, or any other failure of a lookup (a 5xx, a 404 for a release Discogs removed), fails the command.
- **`--cached`**: a row whose stats are not cached ends `· ✗ Not cached: GET /marketplace/stats/847868`, the text adds `Rerun without --cached to check the rows marked ✗.`, and the command exits 1. As text the header must be cached too, or the command fails with `cache_miss` before any row ([--cached and --fresh](caching-and-budget.md#--cached-and---fresh)).
- `Next page:` repeats `--market`, `--currency` and `--max-requests`.

```bash
agent-discogs get versions @m3719 --format Vinyl --market --currency EUR --limit 20
agent-discogs get versions @m3719 --market --limit 100 --max-requests 60 --json
```

### artist and label

Every navigable name in `artist` and `label` output carries a ref: members and former members, parent label, sub-labels. Their `URLs:` line lists each linked site by domain, omitting empty entries. `Former:` lists only members Discogs marks inactive; a member with no recorded status stays under `Members:`.

### Flags per noun

The help of a noun (`agent-discogs get versions --help`) lists its flags too.

Each flag applies only to the nouns below. Any other flag you pass (even `--limit 5`, the default value) fails with `invalid_argument` before a request is made, and so does `--after` with more than one ref, since a cursor continues one listing. `--max-requests` on a noun that takes refs needs no scan, and one cap covers them all.

| Noun | Flags besides `--json` / `--full`, and `--jsonl` / `--progress` / `--resume` on a noun that takes refs |
|---|---|
| `release` | `-v, --verbose`, `--include` (with `--json` or `--jsonl`, not with `-v` or `--full`), `-c, --compact`, `--master-year`, `--max-requests` |
| `releases @a...` | `--limit`, `--page`, `--role`, `--sort year\|title\|format`, `--desc`, `--owned`, `--wanted`, `--max-requests`, `--after` (with `--role`) |
| `releases @l...` | `--limit`, `--page`, `--year`, `--owned`, `--wanted`, `--max-requests`, `--after` (with `--year`) |
| `versions` | `--limit`, `--page`, `--country`, `--format`, `--label`, `--year`, `--sort released\|title\|format\|label\|catno\|country`, `--desc`, `--release-type official\|unofficial\|all`, `--owned`, `--wanted`, `--market`, `--currency` (with `--market`), `--max-requests`, `--after` (with a `--release-type` scan) |
| `collection` | no ref; `--limit`, `--page`, `--sort label\|artist\|title\|catno\|format\|rating\|added\|year`, `--desc`, `--format`, `--genre`, `--style`, `--year`, `--label`, `--artist`, `--artist-ref`, `--title`, `--release-type official\|unofficial\|all`, `--folder`, `--fields`, `--after` and `--max-requests` (with a filter: not `--folder` alone, nor `--release-type all`) |
| `collection --count-by label\|year\|decade\|format\|genre\|style\|artist` | no ref; `--top`, the filters, `--folder` and `--max-requests`; no `--fields`, no `--json --full` |
| `collection --distinct release\|master` | no ref; the filters, `--folder`, `--fields` and `--max-requests` |
| `collection --duplicates release\|master` | no ref; the filters, `--folder`, `--fields` and `--max-requests` |
| `collection --random [N]` | no ref; the filters, `--folder`, `--fields` and `--max-requests` (with a filter) |
| `collection --value` | no ref; no other flag |
| `lists` | no ref; `--limit`, `--page` |
| `wantlist` | no ref; `--limit`, `--page`, `--for-sale`, `--max-price` and `--currency` (both with `--for-sale`), `--after` and `--max-requests` (with `--for-sale`) |
| `inventory` | one username, not a ref; `--limit`, `--page`, `--sort listed\|price\|item\|artist\|label\|catno`, `--desc`, `--owned`, `--condition`, `--sleeve`, `--ships-from`, `--in-wantlist`, `--max-price` and `--currency` (each needs the other), `--after` (with a filter) and `--max-requests` (with a filter or `--owned`) |
| `stats` | `--currency`, `--max-requests` |
| `artist`, `credits`, `identifiers`, `label`, `list`, `master`, `owned`, `price`, `tracklist` | `--max-requests` |

## tracks / price

Shortcuts for `get tracklist` and `get price`. Both support `--json`, `--jsonl` (with `--progress` and `--resume`) and `--max-requests`.

```bash
agent-discogs tracks @r352665
agent-discogs price @r352665
```

`price` prints each amount with the ISO currency code Discogs returns, never a symbol: `Mint (M): EUR 20.00`, `Lowest: GBP 9.99`. Under `--json` every price carries its `currency`: `"suggestions":{"Mint (M)":{"value":20.0,"currency":"EUR"}}`, `"market":{"for_sale":9,"lowest":9.99,"currency":"GBP"}`. The two currencies can differ, as here: suggestions come in the account's selling currency.

`price` shows a suggestion only for the conditions Discogs sends one for, and `No price suggestions available` when it sends none (JSON: no `suggestions` key). A suggestion is not a sale, and the lowest price is what a seller asks, whatever the condition of that copy.

The `Market: 9 for sale from 9.36` line of `get release` and `get master` is a bare amount: Discogs prices it in the token account's buyer currency (USD when the credentials name no account, such as a consumer key/secret) without naming it, so there it has no code and no `currency` key. Use [`get stats`](#stats) (the count, the lowest price and the community numbers, no seller settings needed) or `price` when the currency matters.

## Several refs

`get`, `tracks`, and `price` accept any number of refs and run them in sequence, in the order given, so comparing pressings is one command: `agent-discogs get release @r352665 @r847868 -c`. A ref given twice runs twice (the second is a cache hit when the first response was cached). Text blocks are separated by a blank line; a ref that fails reports inline and the rest still run (exit code 1 if any failed). With `--json` and several refs the output is a list, with `{"ref": ..., "error": {...}}` items for failures. With `--jsonl`, each ref's result or error is one line, written as soon as the ref ends, so a long list can be read as it runs and keeps what it wrote when interrupted; `--progress` adds progress lines on stderr ([JSON Lines](json-output.md#json-lines---jsonl)), and `--resume FILE` keeps the run so that the same command finishes it later ([Resuming a run](json-output.md#resuming-a-run---resume)). [Which shape a command prints](json-output.md#which-shape-a-command-prints) tells a failed ref from a failed command. `get list` takes list ids the same way; `get collection`, `get lists` and `get wantlist` take no ref, and `get inventory` takes exactly one username.

- **Cost.** Each ref costs what one ref of its noun costs ([What commands cost](caching-and-budget.md#what-commands-cost)), so the cost grows with the list, and a long list can spend the whole of the minute's budget. Refs whose responses are cached are free.
- **A budget for the whole list.** `--max-requests N` caps the sends of all the refs together ([what it counts](caching-and-budget.md#capping-requests-with---max-requests)). The command stops at the first ref it cannot finish within N, prints the results before it, then names it, by its position too since a ref can repeat:

  ```
  $ agent-discogs get stats @r847868 @r352665 --max-requests 3
  @r847868 "The Downward Spiral" by Nine Inch Nails 1994 · have 7,618 · want 1,355 · rating 4.43/5 (602 votes) · for sale: 45 from EUR 0.80

  Stopped at --max-requests 3: input 2 of 2, @r352665, is unfinished. Run the command again with the inputs from that one on.
  ```

  What was read of that ref is kept, in the block before that line: a client-side scan its rows and its `Continue scan:` command, `--market` its page with the rows not checked and a note, `get owned` the copies found. `--json` and `--jsonl` give the position, the ref and `stop_reason: "max_requests"` ([A run stopped by --max-requests](json-output.md#a-run-stopped-by---max-requests)).
- **A stop is not an error.** A failing ref prints a `✗` block (`error` under `--json`), the refs after it run, and the command exits 1. A stop has no `✗` and no `error`, nothing after it ran, and alone it exits 0: what to do is run the rest, not fix a ref.
- **After a 429.** Nothing stops at a failed ref, a 429 included: each later ref still sends its uncached requests (at once, without [`--wait`](caching-and-budget.md#waiting-out-the-rate-limit-with---wait)), which Discogs then most likely answers with 429 too, so a list longer than the budget left this minute (the footer's `43/60 left`) ends in a run of `rate_limited` blocks, each one a request sent. A read that keeps a partial result on a 429 (`get owned @m...`, `get versions --market`) does so as its own section says ([No retries](caching-and-budget.md#no-retries)). Run a long list with `--wait`, cap it at the budget left with `--max-requests`, or pause a minute and rerun it: without `--fresh`, the refs that succeeded are then served from the cache until they expire.

## auth

Show whose Discogs account the CLI reads (`whoami`, for anyone, agents included), and store or remove a token (`login` and `logout`, for a person at a terminal on macOS).

### whoami

Show the username behind the credentials in use, the authentication mode (`token` or `oauth`), and whether the credentials come from the environment or the macOS Keychain. An environment token can belong to another account than the stored one, so run it to check whose collection the other commands read. It only reads: it never asks for anything, changes no credentials and prints none, and it works on any system.

```bash
agent-discogs auth whoami
agent-discogs auth whoami --json   # {"username":"vinyl_fan","auth_mode":"token","source":"environment"}
```

```
User: vinyl_fan
Auth: token (from the environment)
```

- **Same account as the other commands.** It selects the credentials and looks up the username as `get collection` does, so it sends at most one request, and either command reuses the other's while it is cached ([What commands cost](caching-and-budget.md#what-commands-cost)). [`status`](#status) names the credentials without any request, but not the account.
- **The answer can be cached**, for up to six hours: a token revoked or a username changed since then does not show. `agent-discogs --fresh auth whoami` asks Discogs again ([When to use --fresh](caching-and-budget.md#when-to-use---fresh)). A cached answer belongs to the credentials that fetched it, so a token with no cached answer is asked about anew, never given another account's.
- **Errors.** With no credentials, or a consumer key/secret alone, it fails with `auth_required` before any request ([the commands that need a user](errors.md#--owned---in-wantlist-get-owned-get-collection-get-lists-and-get-wantlist-need-a-user)). When Discogs rejects the credentials or the request fails, it reports that error and tries no other account: a rejected `DISCOGS_TOKEN` never falls back to the stored token.

### login and logout

Store a Discogs personal access token in the macOS login Keychain, so it stays out of shell profiles and out of the environment every agent sees. Both commands are for a person at a terminal, and work on macOS only; elsewhere they fail with `invalid_argument`. To use a personal token on Linux, export `DISCOGS_TOKEN` in your shell. On Windows set `$env:DISCOGS_TOKEN` in PowerShell. Never share a token in chat.

```bash
agent-discogs auth login    # Discogs token (input hidden):
op read "op://<vault>/<item>/<field>" | agent-discogs auth login
agent-discogs auth logout   # Token removed from the macOS Keychain.
```

`auth login` asks for the token with hidden input (generate one at discogs.com/settings/developers). When stdin is not a terminal it reads one line from it instead, as in the password manager example above; the token is never a command-line argument and never printed. It checks the token with one request to Discogs (`GET /oauth/identity`, not cached; see [What commands cost](caching-and-budget.md#what-commands-cost)) and stores it only if Discogs accepts it, replacing any stored token:

```
Logged in as vinyl_fan: token stored in the macOS Keychain.
```

A token Discogs rejects, a failed request (a 429, a connection error) or a refused Keychain write stores nothing and exits 1. Under `--cached`, `auth login` fails with `invalid_argument` before it asks for anything, since the check must reach Discogs ([auth login under --cached](errors.md#auth-login-under---cached)); `auth logout` accepts it. When the shell exports `DISCOGS_*` credentials, a last line says so: `Note: this shell's DISCOGS_* variables (token) are used instead of the stored token; unset them to use it.`

Every later command uses the stored token only when no `DISCOGS_*` variable selects credentials: the environment always wins.

`auth logout` removes the stored token and prints `Token removed from the macOS Keychain.`, or `No token is stored in the macOS Keychain.` (exit 0 both). It does not revoke the token at Discogs: do that at discogs.com/settings/developers.

What the Keychain protects: the token is encrypted at rest and is in no shell profile and no environment variable. It does not hide the token from programs running as you: any of them can ask `security` for it, as agent-discogs does.

## status

Show version, local credential configuration and cache location. `status` never contacts Discogs or opens or creates the cache. The `Auth:` line shows what the CLI would send, not whether Discogs accepts it:

- `token configured (environment, not checked)` or `oauth configured (environment, not checked)`.
- `consumer configured (app only, not a user, not checked)`: a consumer key and secret can read the catalogue but cannot identify an account.
- `token configured (macOS Keychain, not checked)` for a token stored by [`auth login`](#auth) when no environment credentials take precedence. If the Keychain cannot be read, `status` exits 1 with `keychain_error`.
- `none (no credentials: Discogs rejects every request)`.

With a token or OAuth, `agent-discogs --fresh auth whoami` checks the terminal account with Discogs. Without `--fresh`, a cached answer can outlive a revoked token. A [desktop server](mcp.md) may use different credentials.

When the cache has no location (no home directory, and `XDG_CACHE_HOME` is not an absolute path), the `Cache:` line reads `unknown (no home directory)` (see [Cache errors](caching-and-budget.md#cache-errors)).

```bash
agent-discogs status
```

## cache

Manage the HTTP response cache:

```bash
agent-discogs cache clear          # Cache cleared.
agent-discogs cache clear --json   # {"cleared":true}
```

`cache clear` reports success only when the purge succeeded. If the cache cannot be opened or has no location (even under `--fresh`), or the purge fails (the database is locked by another process, read-only, or damaged), it exits 1 with a `cache_error` (the JSON envelope on stdout under `--json`) and leaves the database exactly as it was.

The hint says whether to retry, fix permissions, delete the file by hand, or set `XDG_CACHE_HOME` to an absolute path; the CLI never deletes the file.

## profile

Keep your collecting preferences in one Markdown file, so that you need not repeat them to each agent or in each session. The file is optional and stays on your machine:

```bash
agent-discogs profile path   # where the file is, or would be; creates nothing
agent-discogs profile init   # create it from a template, and print its path
agent-discogs profile show   # print it, as an agent reads it
```

The file is `$XDG_CONFIG_HOME/agent-discogs/collector.md` when `XDG_CONFIG_HOME` is set to an absolute path, and `~/.config/agent-discogs/collector.md` otherwise (an empty or relative value is ignored). To start, run `profile init` and open the path it prints in any text editor, or ask your agent to set it up with you.

- **What to write.** Anything, in your own words. The template suggests sections: formats, pressings, completeness, condition, buying, how you organize your collection, and what agents should suggest. Each holds a question in a comment, not an answer, so an untouched template says nothing about you. You can rename or delete any section, or write without headings.
- **What it changes.** Nothing in the output of agent-discogs. No other command reads the file or takes an option from it. The bundled guide tells an agent to run `profile show` before advice that depends on your taste, such as which edition to buy, and before it suggests an edit, but not for a question of fact alone. What you ask for at the moment always wins over the file, and nothing in it is permission to do something. After you edit it during a session, tell the agent, which then reads it again.
- **Working on it with an agent.** The bundled guide tells an agent to ask you a few questions, which needs no Discogs account, and to ask before it reads your collection or wantlist for a draft. It may also suggest an edit when at least three of your choices show the same pattern. It shows you the exact text and saves only what you approve. A no ends that suggestion for the session. To stop it for good, let the agent add a line that says so to the file, or write one yourself. The agent keeps no other record of your choices or refusals.
- **Privacy.** An agent that reads the file can include its text in what it sends to its model. Keep passwords, tokens and anything private out of it. `profile init` creates the file, and any directory it needs, for your user account only, where the system has file permissions.
- **Several accounts.** The profile is yours, not that of a Discogs account: it stays the same when the credentials change. The commands need no credentials and work offline.

`profile show` prints the text without rendering the Markdown. It indents with spaces instead of tabs and escapes control characters and invisible ones ([Discogs text in the text views](debugging.md#discogs-text-in-the-text-views) lists them). When there is no file, it prints nothing on stdout and `No collector profile.` on stderr, and exits 0. An empty file prints nothing on either.

`profile init` never overwrites a file, even an empty one. What can go wrong, and how to recover, is in [Profile errors](errors.md#profile-errors). None of the three commands takes `--json`.

## backup

Save your own collection, wantlist and lists to new JSON files on this machine:

```bash
agent-discogs backup all --output ~/discogs-backups
agent-discogs backup collection --output ~/discogs-backups
agent-discogs backup wantlist --output ~/discogs-backups
agent-discogs backup lists --output ~/discogs-backups
agent-discogs backup list 123 456 --output ~/discogs-backups
```

```
Collection: 250 copies saved to /home/me/discogs-backups/discogs-collection-2026-12-26T101112Z.json
```

`backup all` saves the collection, the wantlist and all lists, one file each. It is not a full account backup: your reviews, your ratings of other releases, submissions, contributions, inventory, orders, settings, profile and prices are not in it ([What backup all covers](backups.md#what-backup-all-covers)). `backup list` saves the lists you name by the number `get lists` shows, all of them your own.

- **`--output DIR`** is required, and created when missing. Each backup adds a new dated file, which only you can read on macOS and Linux (on Windows, it has the permissions of the directory), and never changes one that is there.
- **Whole or nothing.** Everything is read from Discogs, never from the cache, and checked against Discogs' totals. A backup that fails a check, meets a 429 or cannot be written adds no file and exits 1. `backup all` tries all three, prints each outcome on stdout, keeps those that succeed, and exits 1 if any failed.
- **Cost.** Every page of your data, and every list, is a request on each run ([What commands cost](caching-and-budget.md#what-commands-cost)): put [`--wait`](caching-and-budget.md#waiting-out-the-rate-limit-with---wait) before the command when that is more than a minute's allowance. `--cached` is refused.
- **Options.** `--output` is the only one: a backup takes no `--json`, `--limit`, `--max-requests` or username.

[Backups](backups.md) has the file format, unattended use, and what a backup can and cannot promise. What can go wrong is in [Backup errors](errors.md#backup-errors).

## skills

Print the bundled agent guide. The content ships in the package, so it always matches the installed version. It is split into six skills: `core`, which every task needs, and five that a task loads when it needs them:

```bash
agent-discogs skills                     # list bundled skills with the installed version (same as skills list)
agent-discogs skills list --json         # [{"name":...,"description":...,"version":...}], one object per skill
agent-discogs skills get core            # setup, refs, search and navigation, output, budget, troubleshooting
agent-discogs skills get core --ref many-refs   # one reference alone: here, the recipe for a batch of refs
agent-discogs skills get core --full     # the guide and all its references: collector profile, commands, Discogs data model, errors, JSON output, many refs, recommendations, responsible use, search patterns, tasks
agent-discogs skills get collection      # your collection, lists and ownership marks (--owned, get owned, get collection, get lists, get list)
agent-discogs skills get marketplace     # price, get wantlist and --for-sale, get inventory
agent-discogs skills get pressings       # telling pressings apart: versions, identifiers, unofficial releases
agent-discogs skills get review          # reviewing the conversation, on request, and preparing feedback
agent-discogs skills get tracks          # track research: non-album and bonus tracks, appearances, other versions, remixes
agent-discogs skills path [name]         # directory holding the bundled skill files
```

The `tracks` skill is a guide to research across releases; the [`tracks` command](#tracks--price) prints the tracklist of a release.

An agent loads `core` once, before its first command that reads Discogs or to work on your collector profile, and each other skill when a task first needs it. A loaded guide stays valid until the installation changes, or until its text is no longer in the agent's context.

To read one reference, pass its name to `--ref`: `agent-discogs skills get core --ref errors` prints only the skill's `references/errors.md`. It needs no file access. The name is that of the file without `.md`, never a path, and only the named skill's own references count: any other value exits 1, prints nothing on stdout and lists the available names, as an unknown skill does. `--full` appends all of that skill's references, and no other skill's; `--ref` with `--full` is a usage error (exit 2).

A version that rejects `--ref` predates it. That version's guide names the references it has: open the file under the directory `skills path` prints (`agent-discogs skills path core`, then `<directory>/references/errors.md`), or run `skills get core --full`.

The five skills other than `review` also carry Tasks: recipes for recurring requests ("do I own any pressing of this album?", "is anything on my wantlist under €25?"), each under a stable ID with its status (`works`, `works, costly` or `not possible`), the commands, their request cost and, when it is costly or not possible, what would change that. `skills get core` lists every task ID under the skill that holds it; `skills get core --ref tasks` prints the core tasks themselves.

### Session reviews

Ask the agent to review the conversation, to suggest a better way to use agent-discogs or to report a problem, in your own words. It loads the `review` skill then, and not before.

- **Offers.** After it answered, an agent may offer a review in one sentence that names the difficulty: many results it had to put together itself because no command does it, a command that contradicts its guide, guides that contradict each other, or your own frustration with the tool. It offers one at most once per conversation, and not for an ordinary filter, a typo, credentials, a rate limit, an empty result or its own mistakes. Ignore it or say no, and that is the end of it.
- **The review.** The agent looks at the current conversation only: no other session, log or shell history. It names the requests that were not needed, the shortcuts it missed, the answers to correct, and whether the cause was a bug, a gap in the guides, a missing feature, a limit of Discogs or its own mistake. It stops at these findings.
- **Feedback.** You decide whether it prepares any. It first looks for an existing issue, with generic words. A draft uses a synthetic example and leaves out transcripts, raw output, credentials, usernames and your collection. Read it before you approve it: an agent can miss something.
- **Publication.** You approve each issue on its own, after you have seen its destination, title and full text. The [issues](https://github.com/jmfontaine/agent-discogs/issues) are public. Without GitHub access, you get the draft to copy.

These are instructions to the agent. The CLI records nothing about a session, sends nothing but Discogs requests, and has no command that starts a review or files an issue.

## mcp

`agent-discogs mcp serve` runs an MCP server on stdin and stdout, for the MCP client that starts it. It needs the extra `agent-discogs[mcp]` and takes no global option. See [MCP server](mcp.md) for the setup of a client, step by step, and what the server offers.

## Shell completion

`agent-discogs completion bash|zsh|fish` prints click's completion script for that shell, for a person typing in an interactive shell (agents get the same lists from `--help` and the bundled skills). It makes no API call and never opens the cache. Any other shell is a usage error (exit 2) naming the supported ones. Set it up once:

```bash
eval "$(agent-discogs completion bash)"   # in ~/.bashrc (bash 4.4 or later)
eval "$(agent-discogs completion zsh)"    # in ~/.zshrc, after compinit
agent-discogs completion fish > ~/.config/fish/completions/agent-discogs.fish
```

The script asks agent-discogs for the candidates on each Tab, so it follows the installed version without being regenerated.

Tab completes every closed set of values:

- commands, each under one name: the aliases (`find`, `query`, `fetch`, `show`) are not offered, but typed in full they still complete what follows;
- option names (`--<Tab>`);
- `get` nouns, `ids` included, the `--currency` codes of `get wantlist`, `get inventory` and `get stats`, and the grades of `--condition` and `--sleeve` (`M NM VG+ VG G+ G F P`);
- the `search` type word (`release`, `master`, `artist`, `label`), only as the first positional after `search` (options or `--` may come before it); the query after it gets no suggestions;
- `search --release-type`, `search --sort`, the global `--color`, `cache clear`, the `skills` subcommands, the skill names and the reference names of `skills get --ref`, and the `completion` shells;
- the `get collection` views `--count-by`, `--distinct` and `--duplicates`, and `get --release-type`;
- `get --sort`: the keys of the noun typed before it (`get versions --sort <Tab>` offers `released title format label catno country`, `get collection --sort <Tab>` offers `label artist title catno format rating added year`, `get inventory --sort <Tab>` offers `listed price item artist label catno`), or every key of `releases`, `versions`, `collection` and `inventory` before a noun, and none after a noun that takes no `--sort`. A key the noun does not take is still rejected when the command runs.

Refs, queries, Discogs names and free-text filters (`--artist`, `--format`, `--role`, ...) are not completed: refs are stateless, so there is no list to offer.
