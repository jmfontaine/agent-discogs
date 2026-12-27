# Caching and request budget

## Cache

HTTP responses are cached automatically for six hours, counted from when each was stored: reading one does not extend it, and any later command that needs the same response reuses it. An entry stored by an earlier version, which kept responses for one hour, keeps its original expiry. The cache is stored at `$XDG_CACHE_HOME/agent-discogs/` when `XDG_CACHE_HOME` is set to an absolute path, and at `~/.cache/agent-discogs/` otherwise. Clear it with `agent-discogs cache clear`, which takes effect immediately. `status` and `--debug` show the lifetime.

A six-hour cache lets extended research resume without fetching the same records again. It is no guarantee of freshness: Discogs data can change at any moment, and [When to use --fresh](#when-to-use---fresh) says when an up-to-date answer is worth another request. Nor is it a blanket permission to keep data: item 5 of "API Use and Restrictions" in the [Discogs API Terms of Use](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use#h_615d1a7c-ec01-4bc6-af1f-5dde6bfecec2) forbids displaying content more than six hours older than what Discogs shows and, separately, storing it longer than the service to your users needs. [Discogs' terms and your account](responsible-use.md) has the other provisions to know.

## --cached and --fresh

Two global flags control the cache for one command. They precede the subcommand and are mutually exclusive (exit code 2 otherwise); after the subcommand, they are [a usage error](errors.md#a-global-flag-after-the-command):

```bash
agent-discogs --cached price @r352665      # serve only from the cache; never touches the API
agent-discogs --fresh get release @r352665 # bypass the cache; go to the API
```

Most commands need neither. A command without a flag serves what the cache holds and sends only the requests it lacks, so there is no need to try it under `--cached` first: with one of two releases cached, `get release` on both sends one request.

- `--cached` is for when nothing may be sent: working offline, no requests left this minute, or reprocessing responses already fetched. A miss says only that the cache cannot serve the response: it is not there, or [`--max-age`](#limiting-age-with---max-age) refuses it. It is not an answer from Discogs, so it never means that something does not exist, is not owned or is not for sale.
- `--fresh` is for an answer that must be current ([When to use --fresh](#when-to-use---fresh)). It neither reads the cache nor stores what it fetches.
- `--max-age`, a third flag, is between a plain command and `--fresh`: it reuses only recent responses ([Limiting age with --max-age](#limiting-age-with---max-age)).

`--cached` fails with a `cache_miss` error (exit code 1) on any request the cache cannot serve, before any network I/O. `auth login`, whose token check must reach Discogs, refuses to run under it ([auth login under --cached](errors.md#auth-login-under---cached)), and so does `backup`, which reads everything anew and stores nothing in the cache, `--fresh` or not ([Backup errors](errors.md#backup-errors)). With several refs, hits print normally and each miss reports inline, exactly like other per-ref failures; under `--json` the miss item carries `error.code == "cache_miss"`. Three lookups instead report a miss inline, beside the data that was read: the want rows of `get wantlist --for-sale` (exit 1), the rows of `get versions --market` (exit 1) and the master of `get release --master-year` (exit 0); all are described below.

The check is exact: it uses the real cache key at the real moment, so a command that issues several requests fails at the first one that is not cached. There is no separate "is it cached?" query because the answer depends on the whole request sequence a command issues.

That includes client-side scans: under `--cached` a scan reads cached pages until its page is full, and the first page the cache does not hold fails the whole command with `cache_miss`, rows read so far included. Cache hits never count against `--max-requests`, so the cap does not stop a cache-only scan early.

`--owned` on `search` and `get inventory` reads your collection through the same cache: under `--cached`, the username or a collection page the cache does not hold fails the whole command with `cache_miss`, as for a scan, and nothing is sent. On `get versions` and `get releases` it reads no collection (each row carries your count), so it needs nothing in the cache beyond what the listing itself needs: with `--json` and an `@m`, `@a` or `@l` ref, the cached listing page alone, and nothing is sent; in text, the cached header lookup too (`get versions @r...` also needs its cached release). `get collection` fails like a scan on the username, the folder list, the fields list (with `--fields`) or a page. Without `--sort` or `--folder`, a filtered `get collection` scan sends the same page requests as the `--owned` read, so it reads from the cache those an `--owned` search or inventory left there (it still asks for the folder list, which `--owned` never reads).

`--wanted` follows the same rules: on `search` it reads your wantlist through the cache, so under `--cached` the username or a wants page the cache does not hold fails the command with `cache_miss` and nothing is sent; on `get versions` and `get releases` each row carries your want count, so it needs nothing beyond the listing's own cached requests.

`get wantlist --for-sale` reads your wantlist through the same cache: under `--cached`, the username or a wants page the cache does not hold fails the whole command with `cache_miss` and nothing is sent. A want whose Marketplace stats are not cached does not fail the command: it becomes a row carrying its own `cache_miss` (`· ✗ Not cached: GET /marketplace/stats/5` in text, then `Rerun without --cached to check the wants marked ✗.`; `error.code == "cache_miss"` under `--json`), counts toward `--limit`, and the command exits 1, like a missed ref of a multi-ref `get`. The want is never reported as not for sale; rerun without `--cached` to check it.

`get versions --market` reads the listing, and as text the master title of the header, before any row: under `--cached` either one not cached fails the command with `cache_miss`, as without `--market`. A row whose Marketplace stats are not cached does not: it ends `· ✗ Not cached: GET /marketplace/stats/847868` (`error.code == "cache_miss"` under `--json`, with no `market`), the text adds `Rerun without --cached to check the rows marked ✗.`, and the command exits 1. With every row cached it sends nothing and exits 0.

`get release --master-year` reads the release, then its master, through the same cache: under `--cached` a release that is not cached fails the ref with `cache_miss` as before, and a cached release whose master is not cached still prints in full, its `Master:` line ending in `· ✗ Not cached: GET /masters/3719` instead of the year (`master_year_error.code == "cache_miss"` under `--json`). That ref does not fail, so the exit code is 0 unless another ref failed: the year is an extra the release does not need. Nothing is sent.

`get inventory` with a filter reads the seller's inventory through the same cache, and `--in-wantlist` reads your wantlist through it first: under `--cached`, the username, a wants page or an inventory page the cache does not hold fails the whole command with `cache_miss` and nothing is sent, as for any other scan. After an empty wantlist read whole, only the first inventory page the scan would read is needed. `get inventory` alone sends no username request, so under `--cached` it fails only when its own page is not cached.

`--fresh` stores nothing, so under it a text `get releases` scan, or a text `get versions --release-type official` (or `unofficial` with `--format`) scan, spends one request on the header every run. With `--max-requests 1` such a scan returns the empty capped page, and its header says to continue with a higher `--max-requests`, since the same cap would spend itself on the header again. `get inventory --in-wantlist` likewise reads the username and the whole wantlist again on every run under `--fresh`: when they spend the cap, its header says to continue with a higher `--max-requests` or without `--fresh` (see [--in-wantlist](commands.md#--in-wantlist)).

`--fresh` fetches every request from the API and does **not** store the response, so a later run without `--fresh` can still be served the older cached entry until its six hours are over.

The `Next page:` / `Continue scan:` command printed under a list repeats `--cached`, `--fresh` or `--max-age` (and `--wait`, `--max-requests`, `--owned`, `--wanted`, for `get versions` `--market` and `--currency`, for `get collection` and `get inventory` `--limit`, their filters, `--sort` and `--desc`, plus `--fields` for the collection, `--in-wantlist` for the inventory, and for `get lists` and `get wantlist` `--limit`, plus `--for-sale`, `--max-price`, `--currency` for the wantlist), so the next page is read under the same cache policy, cap and filter as the first.

### When to use --fresh

A normal read can be up to six hours behind Discogs, which suits catalogue data: titles, labels, tracklists, credits and versions change rarely. Pass `--fresh` when you know the data changed, such as what you own or want after an edit, or when nothing but the present moment will do. It sends every request the command needs again, at the full cost in [What commands cost](#what-commands-cost), and stores none of the answers. For prices and copies for sale, a [short age limit](#limiting-age-with---max-age) usually costs less.

**Ownership and the collection.** A collection read by `--owned` on `search` and `get inventory`, or by `get owned @m...`, is cached for six hours like everything else, and on `get versions` and `get releases` the marks come with the cached listing page, so either way a record added to your collection within the last six hours may still show as not owned. `--fresh` re-reads the collection, or the listing, from Discogs. `get collection` and its views (`--value` included) and `get owned @r...` are as old: use `--fresh` after adding, moving or removing a record.

**Prices and availability.** Suggested prices (`price`), a seller's listings (`get inventory`) and the Marketplace stats read by `get wantlist --for-sale`, `get stats` and `get versions --market` are cached for six hours too, so a copy listed within the last six hours may be missing, and one sold since may still count. `--fresh` re-reads the stats of every want, ref or row checked, one request each (`get stats` re-reads the release too, `get versions` the listing page).

**The wantlist and lists.** A want added within the last six hours may be missing from `get wantlist` and from a `--wanted` or `--in-wantlist` read, and one removed may still be there; `--fresh` re-reads the wantlist (the listing, on `get versions` and `get releases`). A list read by `get list` is cached for six hours like everything else, so an item added to the list or a comment changed within the last six hours may not show; `--fresh` re-reads it.

**The account.** The username `auth whoami` prints is cached for six hours, so a token revoked or a username changed since then does not show; `--fresh` asks Discogs again. The cache keeps each credential's answer apart, so after switching to another token the answer is never the earlier account's.

### Limiting age with --max-age

The global flag `--max-age` (before the command) reuses a cached response only when it was stored at most that long ago, and fetches the rest:

```bash
agent-discogs --max-age 10m price @r352665            # reuse what was stored in the last ten minutes
agent-discogs --cached --max-age 1h price @r352665    # the same check, but send nothing
```

**The duration** is a whole number (one to nine digits) followed by one unit, `s` (seconds), `m` (minutes) or `h` (hours): `30s`, `10m`, `1h`. A bare number, a sign, a fraction, a space, another unit, an uppercase one or two units (`1h30m`) is a usage error, exit 2, before any request ([A --max-age that is not a duration](errors.md#a---max-age-that-is-not-a-duration)).

**What it does.** Each response is checked when the command asks for it, on its own: the release, the suggested prices and the Marketplace stats of one `price`, a header lookup, every page of a list. For example, with those three responses stored 2, 8 and 25 minutes ago, `--max-age 10m` reuses the first two and sends one request, for the third.

- A response stored exactly that long ago is reused. An older one is fetched again, and so is one of unknown age (stored by a version that did not record the time, or later than the system clock now says).
- What it fetches is stored in place of the old response. A later command without the flag reuses it until it expires, and one with a limit while its age is within that limit.
- A failed fetch fails as it does without the flag, and never falls back on the old response. That one stays in the cache for commands that accept its age.
- It never extends the six hours: `--max-age 24h` accepts what a plain command does, except a response of unknown age.
- With `--cached`, a response past the limit or of unknown age is a `cache_miss`, and nothing is sent.
- With `--fresh`, it is a usage error (exit 2): `--fresh` reuses nothing.
- Only the requests sent count against [`--max-requests`](#capping-requests-with---max-requests) and wait under [`--wait`](#waiting-out-the-rate-limit-with---wait). Continuing a capped read reuses its earlier responses only while the limit accepts them, so choose one longer than the whole read takes: under a very short limit, the same cap can be spent on the same first lookups each time.

It changes nothing on `backup`, which never reads the cache, on `auth login`, or on the commands that send nothing.

**Age is the time since the response was stored here**, not since Discogs changed the data: a price stored one minute ago can already be out of date.

**Which limit to choose:**

| The question | Use |
|---|---|
| Titles, tracklists, credits, labels, versions | No flag: they rarely change, so six hours is fine |
| Prices, copies for sale, a seller's listings | `--max-age 10m`, or less right before a purchase |
| Several commands on the same prices in one session | One limit for them all, longer than the session's work on them, so they share responses |
| Something you know changed, such as a record just added to the collection | `--fresh`, which does not update the cache: use it again, or a limit shorter than the time since the change, until the old response expires |

[`--budget-json`](#--budget-json) counts the responses the limit rejected and gives the age of the oldest one reused, and [`--debug`](debugging.md) shows the age of each.

## Lists that change between pages

Each page is cached on its own, so a read of a whole list can join pages cached at different moments, and a list changed between them could lose records or show one twice. The reads of a whole collection (the `--owned` read, `get owned @m...`, `--count-by`, `--distinct`, `--duplicates` and a filtered `--random`) and of a whole wantlist (`--wanted` on `search`, `--in-wantlist`) check their pages, and stop as soon as they cannot be one list:

- a page's total differs from the first page's;
- a copy (a collection record's `instance_id`) or a wanted release appears twice: it is counted once, while two copies of one release still count as two;
- the read reaches the end with another number of records or wants than the total.

The command then answers from what it read, exit 0, as for a read the cap stopped: rows it did not reach read `owned ?` or `wanted ?`, counts are of the distinct records read (one since removed can still be among them, from a page cached before), and `--in-wantlist` scans no listing and prints no `Continue scan:`, since continuing would replay the same cached pages. The text says `the list changed between pages` and to rerun with `--fresh`; in JSON the read's object has `complete: false`, `stop_reason: "listing_changed"` and `hint: "The list changed between pages; rerun with --fresh."`, and the `--debug` scan row ends `stopped: the list changed between pages`. Nothing is retried on its own: `--fresh` reads every page anew in one run, so the pages agree unless the list changes during it. It bypasses the cache without replacing what it holds, so a later run without `--fresh` reads the same cached pages and may report the change again until they expire, six hours after they were stored; `cache clear` ends that sooner, but empties the whole cache, not just this list. A change that leaves the pages consistent goes unnoticed, and the other listings, read a page at a time, are not checked.

`backup` can use nothing less than a whole list, so on any of these it saves nothing and fails ([Backup errors](errors.md#backup-errors)). It reads no cached page, so the cause is a change during the read, or an incomplete answer from Discogs: run it again.

## Cache errors

A cache the CLI cannot use (its directory cannot be created, `cache.db` is a symlink, not a regular file, or owned by someone else, or SQLite cannot open it) fails the first request that needs it with a `cache_error` (exit code 1): the message names the database path and what failed, and the hint says what to fix.

Nothing deletes the database for you; fix its permissions or ownership, or delete it by hand. An API read under `--fresh` never opens the cache, so it still works meanwhile; `cache clear` never skips the cache, `--fresh` or not.

The cache has no location when there is no home directory and `XDG_CACHE_HOME` is not set to an absolute path. `status` then prints its location as `unknown (no home directory)`, and an API read under `--fresh` still works, with no cache at all. A command that needs the cache fails with `cache_error`, `Cache error: could not locate the cache: there is no home directory and XDG_CACHE_HOME is not an absolute path`, and the hint `Set XDG_CACHE_HOME to an absolute path (export XDG_CACHE_HOME=/path/to/cache).`, followed by `--fresh skips the cache.` for a read without `--cached`. `cache clear` fails so too, `--fresh` included: it must reach the real cache. The JSON envelope then has no `path`.

## Budget

Discogs throttles by source IP: 60 requests per minute, as a moving 60-second window; a request without credentials is rejected (401, `auth_required`). After any command that talks to the API, stderr ends with one budget line:

```
api: 3 requests · 43/60 left this minute
api: 0 requests · cached
api: 4 requests · 6/60 left this minute ⚠ pause ~60s before uncached calls
```

The count is what this command spent: every HTTP request sent, including one whose connection failed; a `--cached` miss sends nothing. `43/60` is what Discogs reported after the last request.

`⚠` appears when 10 or fewer requests remain: pause about a minute, or keep to refs that are already cached (`--cached` guarantees zero spend). When the limit Discogs reported is below 60/min (the anonymous tier), the warning suggests setting `DISCOGS_TOKEN` instead; which credentials are set does not change it.

The line is on stderr and never inside `--json` output; commands that make no request (`status`, `profile`, `skills`, `cache clear`, `completion`) print nothing.

### --budget-json

For a program deciding whether another lookup can run, the global flag `--budget-json` (before the command) ends stderr with one more line: `api-budget: ` and a JSON object, after the budget line and the `--debug` panel, so it is always the last line of stderr. stdout and the exit status are the same as without it.

```
api-budget: {"requests":3,"cache_hits":1,"cache_misses":0,"cache_stale":1,"oldest_cache_hit_seconds":480,"rate_limited":1,"remaining":43,"limit":60,"retry_after":30}
```

| Key | Value |
|---|---|
| `requests` | HTTP requests this command sent, one whose connection failed included (the budget line's count) |
| `cache_hits` | Requests the cache answered |
| `cache_misses` | Requests `--cached` refused (each a `cache_miss`) |
| `cache_stale` | Lookups that found a cached response [`--max-age`](#limiting-age-with---max-age) rejected, too old or of unknown age. The request was then sent, refused by `--max-requests`, or a miss under `--cached`, so it can be counted in `requests` or `cache_misses` too. A response that was never cached, or had expired, is not counted |
| `oldest_cache_hit_seconds` | The age of the oldest cached response used, in whole seconds, rounded down |
| `rate_limited` | 429 responses |
| `remaining`, `limit` | Requests left this minute and the per-minute limit, from the last response of this command that reported them; a later cache hit or a response without them never erases them |
| `retry_after` | The `Retry-After` of the last 429, in whole seconds, rounded up (`0`: retry now), whether the 429 failed the command, failed one ref or stopped a scan early |

A value is `null` when it is unknown, never `0`: `remaining` and `limit` when no response of this command reported them (a run served from the cache, a failed connection), `oldest_cache_hit_seconds` when the cache answered nothing or one response it gave has no known age, `retry_after` when there was no 429 or the last one gave no usable `Retry-After`. Each command starts from nothing: what an earlier command learned is never carried over. The line holds no credentials and no request URLs. Like the budget line, it is left out when the command made no request, and it is never colored.

## What commands cost

What commands cost (network requests; listing rows are per ref). `--jsonl` costs what `--json` costs, and `--jsonl --full` what `--json --full` costs; under [`--resume`](json-output.md#resuming-a-run---resume), only the inputs left to run cost anything:

| Command | Requests |
|---|---|
| `get artist\|label\|master\|release\|credits\|identifiers\|tracklist`, `tracks` | 1 per ref |
| `get release --master-year` | 1 per ref, plus 1 per release with a master whose master is not cached (`GET /masters/{id}`, shared with `get master` and between releases of one master; under `--fresh`, 1 per such ref): at most 2 per ref, 20 for 10 refs |
| `get price`, `price` | 3 per ref (`--json --full`: 2, the release itself is not read) |
| `get stats` | 2 per ref, the release then its Marketplace stats: 20 for 10 refs. The release request is the one `get release` and `get price` send, the stats request the one `get price` sends without `--currency` and `get wantlist --for-sale` sends with the same `--currency` (or none), so they share the cache. A release that does not exist costs 1 (no stats request). Another `--currency` is another stats request: a rerun with a new code sends 1 per ref, the stats only. Under `--cached`, a ref whose release or stats is not cached is its own `cache_miss` block and nothing is sent. No username or profile request |
| `get releases @a...`, `get releases @l...`, `get versions @m...` (also with `--release-type all`, the default, or `unofficial` without `--format`, filtered by Discogs) | `--json`: 1; text: 2 (the header's artist, label or master name) |
| `get versions @r...` | 2, text or `--json` (the release, for its master, then the list) |
| Client-side scans: `get releases @a... --role`, `get releases @l... --year`, `get versions @m... --release-type official` (or `unofficial` with `--format`) | `--json`: one per 100 rows scanned; text: one more, for the header name (`get versions @r...`: one more in either mode, the release, which also gives the header its title) |
| `get versions --market` | the listing's own cost, then 1 per row shown (its Marketplace stats). For N rows, a server-side page is 1 + N with `--json` and `@m...`, 2 + N as text with `@m...` (the header is read first) and 2 + N in either mode with `@r...` (the release lookup); a scan of S pages (`--release-type official`, or `unofficial` with `--format`) is S + N, 1 + S + N and 1 + S + N. `--limit 100` is 101 requests with `--json` on a server-side page. Lookups whose responses are still cached are free, so a rerun after a partial read sends only the rest; another `--currency` is another request per row. Pass `--max-requests` for long pages (fewer rows are then looked up) |
| `search artist\|label`, `search --release-type all`, `search --release-type unofficial` (filtered by Discogs, without `--format`) | 1 |
| Other searches (`--release-type official`, the default, or `unofficial` with `--format`): client-side scans | one per 100 rows scanned |
| `search release ... --added-since` (experimental) | 1 per release the search matches in the window (before `--release-type` filtering), plus 1 per 100 search results and 1 for the older release that ends the scan, if there is one. Each lookup is the request `get release`, `get credits` and `get identifiers` send for that release, so running one of them on a release the scan looked up sends nothing until the response expires (six hours from storage), with the same credentials and neither command under `--fresh` |
| `--owned` or `--wanted` on `get versions` and `get releases` | 0: each row carries your own counts, so no username, no collection page and no wants page is read |
| `--owned` on `search` and `get inventory` (added to the listing's own cost) | 1 for the username, plus 1 per 100 records of your collection, then free while cached; nothing when the page has no release row (a master, artist or label row is never marked), when the listing's own scan stopped on a 429, or, on `get inventory`, when `--in-wantlist` stopped short (no rows) |
| `--wanted` on `search` (added to the listing's own cost) | 1 for the username (shared with `--owned`), plus 1 per 100 wants (at least 1), then free while cached; nothing when the page has no release row, or when the listing's scan or the `--owned` collection read stopped on a 429. With both flags: the listing + 1 + the collection pages + the wants pages |
| `get owned @r...` | 1 for the username, plus 1 per ref, plus 1 for the folder list when any ref is owned (`--json --full`: no folder list) |
| `get owned @m...` (one or several masters) | 1 for the username, plus 1 per 100 records in your collection (1 when it is empty), read once per command whatever the number of master refs or the master's versions, plus 1 for the folder list when any copy is found (`--json --full`: none). Release refs mixed in add 1 each; the username and the folder list are shared. `--cached` fails each master ref with `cache_miss` when the username or a page is not cached |
| `get collection` (`--folder` alone: that folder's pages) | 1 for the username (shared with `--owned`), plus 1 for the folder list (`--json --full`: none, it names folders by id, unless `--folder` needs the list to resolve the name), plus 1 for the fields list with `--fields` (read after the folder list, once, then free while cached), plus 1 per page of up to 100 records (`--limit`) |
| `get collection` with a filter: `--release-type official` or `unofficial`, `--format`, `--genre`, `--style`, `--year`, `--label`, `--artist`, `--artist-ref` or `--title` (a client-side scan; with `--folder`, of that folder only) | 1 for the username, plus 1 for the folder list (`--json --full`: none, unless `--folder`), plus 1 for the fields list with `--fields`, plus 1 per 100 records scanned; without `--sort` or `--folder`, the pages are the ones the `--owned` read caches |
| `get collection --value` | 3: the username (shared with `--owned`), your profile (its currency) and the collection value |
| `get collection --count-by` (with or without filters) | 1 for the username (shared with `--owned`), plus 1 per 100 records in your collection (1 when it is empty): `1 + max(1, ceil(N/100))` for N records; the pages are the ones the `--owned` read caches, and no folder list is read. With `--folder`: 1 more for the folder list, then that folder's own pages, `2 + max(1, ceil(F/100))` |
| `get collection --distinct` or `--duplicates` (with or without filters) | 1 for the username, 1 for the folder list (none under `--json --full` without `--folder`), plus 1 per 100 records (1 when empty): `2 + max(1, ceil(N/100))` for N records; the same pages as `--count-by` and the `--owned` read. `--fields`: 1 more for the fields list. With `--folder`: that folder's own pages |
| `get collection --random [N]`, unfiltered | 1 for the username, 1 for the folder list (none under `--json --full` without `--folder`), page 1 (100 records, for the total), then 1 per other page holding a pick: `3 + d` (`2 + d` under `--json --full` without `--folder`), at most `3 + min(N, P - 1)` for P pages; the pages `--owned` caches. `--fields`: 1 more for the fields list. With `--folder`: that folder's own pages |
| `get collection --random [N]` with a filter | the whole read of `--duplicates`: `2 + max(1, ceil(N/100))` for N records, whatever the number drawn |
| `get wantlist` | 1 for the username (shared with `--owned`), plus 1 per page of up to 100 wants (`--limit`) |
| `get wantlist --for-sale` (on top of the above) | 1 per want checked (its Marketplace stats, `GET /marketplace/stats/{id}`, cached for six hours), with wants read 100 a request and no default cap: a sparse match costs about one request per want on the list, so 500 wants is about 500 requests, roughly nine minutes of the 60 a minute budget. Pass `--max-requests` |
| `get inventory <username>` | 1 per page of up to 100 listings (`--limit`); no username request, no user needed (any credentials do) |
| `get inventory` with `--condition`, `--sleeve`, `--ships-from` or `--max-price` (a client-side scan) | 1 per 100 listings scanned: a seller with 50,000 listings is 500 requests, over eight minutes of the 60 a minute budget. Pass `--max-requests` |
| `get inventory --in-wantlist` (on top of the above) | 1 for the username (shared with `--owned`), plus 1 per 100 wants, all before the first listing is read; when `--max-requests` or a 429 stops that read, no listing is scanned. An empty wantlist read whole replaces the scan with 1 inventory page, for the totals: at most 3 requests in all, whatever the seller's size |
| `get lists` | 1 for the username (shared with `--owned` and `get wantlist`), plus 1 per page of up to 100 lists (`--limit`) |
| `get list <id>...` | 1 per list, whatever its length (every item comes in one response) |
| `backup collection` | 3 (the username, the folder list, the fields list), plus 1 per 100 copies, at least 1. No `backup` reads the cache, so each costs the same on every run |
| `backup wantlist` | 1 for the username, plus 1 per 100 wants, at least 1 |
| `backup lists` | 1 for the username, plus 1 per 100 lists, at least 1, plus 1 per list |
| `backup list <id>...` | 1 for the username, plus 1 per 100 lists you have, at least 1, plus 1 per list named; an ID that is not one of your lists stops it before that |
| `backup all` | `backup collection`, `backup wantlist` and `backup lists`, with the username asked once: for 250 copies, 120 wants and 7 lists, 3 + 3, then 2, then 1 + 7 |
| `auth login` | 1, the token check (`GET /oauth/identity` with the entered token), never cached: every run that checks a token sends it (under `--cached` it refuses before asking). `auth logout` sends none |
| `auth whoami` | 1, the username (`GET /oauth/identity`, shared with `get collection`) |
| Repeating a command | A response is served from the cache for six hours after it was stored (a hit does not renew it), so repeating a command sends only the requests whose responses are no longer cached, or which its own [`--max-age`](#limiting-age-with---max-age) refuses: none when the first run completed and its responses are all still reused. A rerun still sends requests after a run that stopped early, at `--max-requests` or on a 429 (it sends the pages the first run did not reach, and under a cap it spends the cap on them, so it reads further), and for `get collection --random`, which draws again. `--fresh` sends everything again |

A scan reads 100-row pages until the page is full or the list ends: a dense filter costs one request, and a sparse one over 2,000 results up to 20.

## Capping requests with --max-requests

A command has no cap unless you give one. A tool call of the [MCP server](mcp.md#the-request-cap) has one by default.

`--max-requests N` caps the HTTP sends of the whole command: header lookups, the username, the folder and fields lists, every page and, on a command that takes refs, every ref together. A failed send counts. Cache hits are free and never count, so a rerun of the same command while its responses are cached (and within the limit of `--max-age`, if given) spends the cap on the requests the first run did not reach, and reads further. `N` must be 1 or more, otherwise `invalid_argument` before any request.

**On a command that takes refs** (`tracks`, `price`, and `get` with any noun of [Flags per noun](commands.md#flags-per-noun) that takes them), it is accepted with one ref or several, scan or not, and it is a hard limit: request N + 1 is never sent, whatever it is for (a header lookup, a server-side page, the username). Send N itself is no stop: the refs after it are still answered as long as the cache holds their responses. The first request past the cap stops the command at that ref: the results before it are kept, the refs after it are not read, not even cached ones, and the output names the unfinished ref and its position ([Several refs](commands.md#several-refs)). A stop is not a failure: the command exits 0 unless a ref failed.

**On the other commands** it is accepted only where something can stop: `get collection` and `get inventory` with a filter (see [Client-side scans](commands.md#client-side-scans)), the scans of `search`, `search --added-since` (see [Releases added since a date](commands.md#releases-added-since-a-date)), or one of the reads of the table below. The rejection messages are in [Errors](errors.md).

A scan that stops at the cap prints a `Continue scan:` command under its rows that repeats `--max-requests`, with `scan stopped at --max-requests N` in the header (`capped: true`, `stop_reason: "max_requests"` in JSON).

When the cap refuses the scan's first page (header lookups, or earlier refs, spent it and the cache does not hold the page), the scan has not started: its header says so and shows no counts, and JSON's `total_items`/`total_pages` are `null`.

Each command below is described once here, for what the cap counts and, without refs, where it is accepted, and once in its own section, for what it does when the cap stops it (header text, `Continue scan:`, JSON keys, rows left unchecked):

| Command | What the cap counts and where it is accepted |
|---|---|
| [`--owned`](commands.md#marking-rows-with---owned) on `search` and `get inventory` | Counts every send of the command (the listing page, the username and the collection pages), but only stops what can stop: a scan and the collection read. A server-side listing page is always sent; the username and the collection pages are then asked only while the cap allows. Accepted on `search` with `--owned` or `--wanted` (a server-side search with neither rejects it), and on `get inventory` with `--owned` or a filter |
| [`--wanted`](commands.md#marking-rows-with---wanted) on `search` | Caps the wantlist read the way it caps the `--owned` collection read: the read comes after the listing (and after the `--owned` collection read when both flags are given), and every send of the command counts |
| [`get collection`](commands.md#collection) with a filter | Accepted with a filter, which makes it a client-side scan (of the `--folder`'s pages when given); `--folder` alone pages server-side and takes none. The username and the folder list are read before the scan, the way a text header is read, and the fields list after them with `--fields`, so the cap counts them first |
| [`get collection --count-by`](commands.md#--count-by) | Accepted with or without a filter: it reads the whole collection, the username first (then the folder list with `--folder`), 100 records a request. Cache hits are free, so rerunning reads further: with `--max-requests 3`, the first run reads the username and 2 pages, the second finds them cached and can read up to 3 more pages |
| [`get collection --distinct`](commands.md#--distinct) and [`--duplicates`](commands.md#--duplicates) | Accepted with or without a filter, like `--count-by`: the username and the folder list first (then the fields list with `--fields`), then 100 records a request. A rerun reads further for the same reason |
| [`get collection --random`](commands.md#--random) | Accepted with a filter only, which makes it a scan of the whole collection like `--duplicates` (the username and the folder list first). An unfiltered draw takes no cap: it reads page 1 and the pages of its picks only |
| [`get wantlist --for-sale`](commands.md#--for-sale) | Accepted with `--for-sale` only, and 3 or more: the username, a wants page and one want's stats, which a cold cache or `--fresh` sends on every run. Counts every send, the username first. A scan has no default cap and spends a request per want (see [What commands cost](#what-commands-cost)), so an uncapped run over a long wantlist can end on a 429 once the per-minute budget is gone: pass it (60 is one minute of budget) |
| [`get owned @m...`](commands.md#a-master-any-pressing) | Counts the username, the collection pages (read once per command, shared by every master ref), then the folder list when a copy was found |
| [`get versions --market`](commands.md#--market) | Counts the text header, the listing page (or the pages of a `--release-type` scan), then each row's Marketplace lookup, in that order, over every ref of the command |
| [`get inventory`](commands.md#inventory) | Accepted with a filter or `--owned` only (alone it pages server-side, one request per page). Counts every send: the username, the wants pages `--in-wantlist` reads, the inventory pages and the collection pages of `--owned`. With a filter, pass it (see [What commands cost](#what-commands-cost); 60 is one minute of budget) |

Agents whose tool calls have a time limit should pass `--max-requests`.

## Waiting out the rate limit with --wait

The global flag `--wait` (before the command) lets a long read finish without splitting it into batches of a minute:

```bash
agent-discogs --wait get stats @r847868 @r352665 --jsonl
agent-discogs --wait get releases @a3857 --role Main --limit 100
```

- **When it waits.** After a response that says no request is left this minute, or a 429, the next request waits: as long as the 429's `Retry-After` says, 60 seconds at most, and 60 seconds when there is none. This covers every request of the command, across refs, scans, header and account lookups. Nothing waits before the first such response.
- **What never waits.** A response served from the cache, a `--cached` miss, and a request `--max-requests` refuses. A wait is no request, so it costs none of the cap and does not count in the budget line.
- **What it does not change.** No failed request is sent again. A 429 still fails the command or its ref, or keeps the part read where a command does so ([No retries](#no-retries)); only the next request is delayed, so the refs after it can succeed. A 5xx or a failed connection is that request's error, as without `--wait`.
- **It covers one command.** Each command starts from nothing, so its first request is sent at once whatever the command before was told, and can still get a 429. The budget line's `⚠` says when to pause between commands. Other programs that use the same IP address spend the same allowance, so a 429 can also come between two waits.
- **Continuations.** A printed `Next page:` or `Continue scan:` command keeps `--wait`.
- **How long it can take.** About a minute for every 60 requests past the allowance left. Under a tool-call time limit, bound the command with `--max-requests`. `--debug` shows each wait on stderr as it starts. Ctrl-C ends a wait at once: nothing more is sent, exit 130.

It applies to every command that reads Discogs, and changes nothing on `status`, `cache`, `profile`, `skills` and `completion`, which send nothing, nor on `auth login`, which sends a single request to check the token.

## No retries

The CLI reports; it never retries on your behalf, and waits only under [`--wait`](#waiting-out-the-rate-limit-with---wait). Each request is sent once: a 429, a 5xx, or a connection failure is reported as that request's error without a retry, and retrying is the caller's call. With several refs, the failing ref gets its error block and the rest still run (exit 1), each sending its own uncached requests: after a 429 and without `--wait`, the later refs most likely get a 429 each, every one a request sent ([Several refs](commands.md#several-refs)). What a 429 error says is in [Errors](errors.md#rate-limited-429).

One exception: a 429 partway through a client-side scan returns the rows read so far, exit 0, with a `Continue scan:` command and `stop_reason: "rate_limited"` (plus `retry_after` when Discogs sent one) under `--json`. A 429 on a scan's first page is the usual error.

A 429 on the first request a command needs (the username, or the first page) is the usual `rate_limited` error. After it, each read keeps what it has read, and the command says so in its own section: [`get wantlist --for-sale`](commands.md#--for-sale) (a 429 on any stats request, first page included), [`get versions --market`](commands.md#--market) (the lookups stop, the rows read keep their numbers), [`get inventory`](commands.md#inventory) and [`--in-wantlist`](commands.md#--in-wantlist), [`--owned`](commands.md#marking-rows-with---owned) and [`--wanted`](commands.md#marking-rows-with---wanted) (the rows not reached read `owned ?` or `wanted ?`), [`get owned @m...`](commands.md#a-master-any-pressing), [`--count-by`](commands.md#--count-by), [`--distinct`](commands.md#--distinct), [`--duplicates`](commands.md#--duplicates) and [`--random`](commands.md#--random). The exceptions are there too: an unfiltered `--random` fails on a 429 on any page, and the `--owned`, `--wanted` and `get owned @m...` reads and the `--in-wantlist` wantlist read never fail the command, the username and the first page included (a stopped `--in-wantlist` read prints the empty capped page, exit 0).
