# JSON output

## Projections

`search`, `get`, `tracks`, and `price` accept `--json` (as do `auth whoami`, which prints `{"username","auth_mode","source"}` with `source` `"environment"` or `"keychain"`, `cache clear`, which prints `{"cleared":true}` or the error envelope, and `skills list`, which prints one `{"name","description","version"}` object per bundled skill). The output is a compact projection of what the text view shows — refs, names, catalog numbers, counts — not the raw Discogs record, so a release is ~2 KB instead of the 50–65 KB of a full record with many credits and images. `-v` adds the notes, credits, identifiers, companies and image URLs of a release: 17–25 KB for such a record, about half of it image URLs (~240 bytes an image).

Empty fields are omitted, so test for a key rather than for null; for the `pagination` envelope, see [Pagination](#pagination).

Each release, master, artist, label, search result, list (`get list`) and `get lists` row also carries `url`, its page on the Discogs website, always absolute: `"url":"https://www.discogs.com/release/847868-Nine-Inch-Nails-The-Downward-Spiral"`. Use it to hand a person a link; text output leaves it out to save tokens.

Rows of `get versions` and `get releases` carry `url` only when Discogs includes a link (`uri`) in the row, which it does not today, and the release facets (`tracks`, `price`, `get stats`, `get credits`, `get identifiers`) never do: use `get release @r... --json` for the link.

Release and master rows of `search`, and the rows of `get versions` and `get releases` (artist and label), carry Discogs' community counts as integers: `have`, how many Discogs users own the release, and `want`, how many want it (`"have":7544,"want":1113`). They come with the listing page, at no extra request. `0` is kept; a count Discogs did not send is left out, so a row with no community data has neither key. `--full` keeps them where the record holds them: `community.have`/`want` on search results, `stats.community.in_collection`/`in_wantlist` on the others.

An artist or label `profile`, release `notes` (`-v`) and a list's `description` carry Discogs' markup converted as in the text view, line breaks kept: `[l647]` → `@l647`, `[a=Name]` → `Name`, `[url=https://host/path]text[/url]` → `text (host)`, and `[b]` and the other formatting tags removed, their text kept. The conversion adds no escape code. See [Profiles and notes](commands.md#profiles-and-notes) for every tag. `--json --full` keeps these fields as Discogs sent them, markup included.

`credits` is grouped by role: `{"Producer":[{"ref":"@a20661","name":"Flood","tracks":"1, 2"}],...}`. Tracklist rows carry `"type": "heading"` or `"type": "index"` when they are not plain tracks, and an index row nests its parts under `sub_tracks`.

Errors under `--json` are described in [Errors](errors.md#errors-under---json).

## Companies and images

`get release -v --json` adds `companies` and `images`, and [`--include`](commands.md#release) either one alone, both from the release's own response and in Discogs' order. An excerpt, with two adjacent entries of this release's 16 under `companies`, and one image:

```json
{"ref":"@r847868",...,"companies":[{"role":"Glass Mastered At","ref":"@l27576","name":"Specialty Records Corporation"},{"role":"Pressed By","ref":"@l27576","name":"Specialty Records Corporation"}],"images":[{"type":"primary","uri":"https://i.discogs.com/...","width":600,"height":534}]}
```

- `companies` has one entry per role, so a company in two roles appears twice. `catno` is present when Discogs has one for that role, and `ref` when the company has an id.
- `images` is in no text view. `uri` is the full-size image, `type` is `primary` or `secondary`, and `width` and `height` are its size in pixels. A field Discogs did not send is absent: an entry with no `uri` is an image whose URL is not available. The thumbnail (`uri_150`) is in `--full` only. Nothing is downloaded.
- A release with no companies, or no images, has no such key, even when `--include` asks for it.

## Pagination

A page of a listing is wrapped as `{"pagination":{...},"results":[...]}`. Two documents have their own shape instead: [`get collection --random`](#collection) (`{"random":{...},"results":[...]}`) and [`search release ... --added-since`](#releases-added-since-a-date) (`{"complete","total","boundary","results"}`). The `pagination` envelope is the exception to omitted empty fields:

- `page`, `total_items` and `total_pages` are always present, with `null` totals only when a scan stopped before reading any page;
- a filtered list always adds `filtered`, `capped` and `next_cursor`, `null` when nothing remains;
- a capped one adds `stop_reason`, plus `retry_after` for a 429 when Discogs sent one, or a `hint` with `"listing_changed"` (a whole-list read the page needed found the list changing between pages: [Lists that change between pages](caching-and-budget.md#lists-that-change-between-pages));
- a label catalogue page (`get releases @l...`) that dropped rows equal to the row Discogs sent just before them adds `duplicates_dropped`, their count, only when it is above 0: `results` holds the remaining rows, and `total_items` and `total_pages` keep Discogs' counts, repeats included (see [Repeated rows in a label catalogue](commands.md#repeated-rows-in-a-label-catalogue)).

In a filtered list, the totals describe the listing before the filter, not your pages: `page` counts pages of `--limit` matching rows, while `total_items` is the unfiltered total (the `≤N` of the text header) and `total_pages` counts the 100-row pages the scan reads from Discogs.

For example, the second page of `get releases @l647 --year 1994 --limit 2 --json` reported `"page":2,"total_items":2723,"total_pages":28`: 28 is the number of Discogs pages a full scan reads, not the number of pages of matches, which nothing tells in advance. Continue with `next_cursor` until it is `null`.

## A run stopped by --max-requests

When `--max-requests` runs out, `get` with refs, `tracks` and `price` end their `--json` output with the first unfinished input: its `position` (from 1), its `ref` as typed and `"stop_reason":"max_requests"`, exit 0 unless another ref failed.

```bash
agent-discogs get stats @r847868 @r352665 --max-requests 3 --json
```

```json
[{"ref":"@r847868","title":"The Downward Spiral",...},{"position":2,"ref":"@r352665","stop_reason":"max_requests"}]
```

- With one ref, the document is that object alone, not a list.
- When there is a document to keep, the same three keys are added to its document, so its rows and its cursor stay. A client-side scan always has one, even when it read no page; so do a `--market` page and the copies of a `get owned` ref once they are read: `{"pagination":{...,"stop_reason":"max_requests"},"results":[...],"position":1,"ref":"@a3857","stop_reason":"max_requests"}`.
- **Telling them apart.** An item with `error` is a ref that failed. An item with `stop_reason` beside `position` is the stop: it is always the last item, and the refs past its position were not read. Any other item is the document of its ref. `--jsonl` says it with `kind`: [JSON Lines](#json-lines---jsonl).

## Which shape a command prints

Check the shape before you match output with inputs. A command that takes refs prints one of these:

| Output | Exit | Meaning |
|---|---|---|
| Nothing on stdout, `Usage:` and `Error:` text on stderr | 2 | A usage error, such as an unknown option (`--jsn`). Nothing ran, with `--json` or without. Fix the command line |
| One object `{"error":{...}}`, several refs given or `--jsonl` | 1 | An error of the whole command, such as `--limit` on `get release`. It belongs to no input, not even the first. The message says what to change. Under `--jsonl` it can follow records already written, when the `--resume` file can no longer be written: those stay valid |
| One object, one ref given with `--json` | 0 or 1 | The document of that ref, or its `error`; the error of the whole command looks the same |
| A list, several refs given with `--json` | 0 or 1 | One item per ref in the order given, a failed one as `{"ref","error"}`. After a `--max-requests` stop, the stop is the last item and the later refs have none |
| Lines with `kind`, under `--jsonl` | 0, 1 or 130 | One record per input reported, with its `position`: a `--max-requests` stop leaves out the later inputs, `--resume` the finished ones ([JSON Lines](#json-lines---jsonl)) |

`--json` prints once every ref is done, so an interruption loses what was read. For a long list, `--jsonl` with [`--resume`](#resuming-a-run---resume) keeps each result as it comes and finishes the rest later. Match records with inputs by `position`: a ref can be given twice, and the number of lines is not the number of inputs done, since the last line can be an unfinished one.

## Releases added since a date

`search release ... --added-since YYYY-MM-DD --json` (see [Releases added since a date](commands.md#releases-added-since-a-date)) returns the whole window at once, with no `pagination`, no `next_cursor` and no `--page`: there is nothing to continue.

```json
{"complete":true,"total":1,"boundary":{"ref":"@r352665","added":"2005-01-03T23:17:26-08:00"},"results":[{"ref":"@r847868","url":"https://www.discogs.com/release/847868-Nine-Inch-Nails-The-Downward-Spiral","title":"Nine Inch Nails - The Downward Spiral","year":1994,"country":"US","label":"Nothing Records","catno":"92346-2","formats":"CD (Album)","added":"2026-09-01T10:15:00-07:00","master":"@m3719"}]}
```

- `complete` is `false` when `--max-requests` stopped the walk before it reached the first release older than the cutoff, so releases may be missing.
- `total` counts the rows found, after `--release-type`, before an explicit `--limit`, which cuts `results` only.
- `boundary` is the first release the scan found before the cutoff, with its `ref` and `added` timestamp. It is not a match: `total` and `results` leave it out, and it is taken before any local `--release-type` filtering, so it may be of another release type. The key is absent when the search ran out of results before the cutoff, or when `complete` is `false`. What it proves rests on the [order Discogs returns](commands.md#releases-added-since-a-date).
- A row is `ref`, `url`, `title` (`Artist - Title`), `year`, `country`, `label`, `catno`, `formats`, `added` and `master`, with empty fields dropped. `formats` is one string, as `get release` gives it, not the `format` array of a search row; `added` is the full RFC 3339 timestamp of when the release was added to Discogs.
- Under `--json --full` each row is the SDK's release record; `boundary` stays the same two fields.

## Owned rows

Under `--owned` (`search`, `get versions`, `get releases`, `get inventory`; see [Marking rows with --owned](commands.md#marking-rows-with---owned)), each release row gets `owned`. On `search` and `get inventory`, which read your collection to decide, the document also gets `collection` next to `pagination`:

```json
{"pagination":{...},"results":[{"ref":"@r352665","title":"...","have":812,"want":95,"owned":2},{"ref":"@r847868","title":"...","have":40,"want":3,"owned":0}],"collection":{"complete":true,"records_read":250,"total_records":250}}
```

- `owned` is an integer, the number of copies you own, `0` when you own none, or `null` when it is undecided. It is an exception to omitted empty fields: `0` and `null` are always present. `have` and `want` are Discogs' community counts, not yours.
- On `get versions` and `get releases`, `owned` is the count Discogs sends on the row itself for the authenticated user, and `null` on a row that carries none; no collection is read, so the document has no `collection` object. Its absence means there is no partial read to account for.
- On `search` and `get inventory`, `0` is reported only when the whole collection was read. After a partial read, a release found in the part read shows the count found so far (it may be short) and every other row is `null`.
- Only release rows carry `owned`; a master, artist or label row has none. Under `--full` it is added to each release record the SDK returns.
- `collection` (`search` and `get inventory`) is `{"complete": bool, "records_read": int, "total_records": int|null}`. A read that stopped early adds `stop_reason` (`"max_requests"`, `"rate_limited"`, or `"listing_changed"` with `hint: "The list changed between pages; rerun with --fresh."`, see [Lists that change between pages](caching-and-budget.md#lists-that-change-between-pages)) and, for a 429 when Discogs sent a usable `Retry-After`, `retry_after`; `total_records` is `null` when nothing was read. A 429 on the username or the first collection page, or a listing scan that already stopped on one, reads nothing: `{"complete":false,"records_read":0,"total_records":null,"stop_reason":"rate_limited","retry_after":30}` and every release row has `owned: null`. A page with no release row has neither `owned` nor `collection`.

`get owned @r... --json` prints `{"ref":"@r352665","owned":2,"folders":["Vinyl","Uncategorized"]}`, or `{"ref":"@r847868","owned":0}` when not owned. Several refs give a list, with `{"ref","error"}` items for failures. `--full` prints `{"instances":[...]}`, your collection records for the release as the SDK normalizes them (their folders by id, not name).

`get owned @m... --json` prints one document per master, from one read of your whole collection:

```json
{"ref":"@m3719","owned":3,"releases":[{"ref":"@r847868","owned":1,"folders":["Vinyl"]},{"ref":"@r352665","owned":2,"folders":["Vinyl","Uncategorized"]}],"collection":{"complete":true,"records_read":250,"total_records":250}}
```

`owned` is the total of copies across the master's releases: `0` when you own none (then there is no `releases`), `null` when `--max-requests`, a 429 or a [collection that changed between pages](caching-and-budget.md#lists-that-change-between-pages) stopped the read before any copy was found. Each `releases` item is what `get owned @r...` prints for that release, in the order of its first copy in the collection. Every master document carries the `collection` object above, complete or not, so `collection.complete` reads the same way everywhere. `--full` prints `{"instances":[...],"collection":{...}}`: the matching collection records as the SDK normalizes them, in collection order, folders by id.

## Wanted rows

Under `--wanted` (`search`, `get versions`, `get releases`; see [Marking rows with --wanted](commands.md#marking-rows-with---wanted)), each release row gets `wanted`, after `owned` when both flags are given. On `search`, which reads your wantlist to decide, the document also gets `wantlist`:

```json
{"pagination":{...},"results":[{"ref":"@r352665","title":"...","have":812,"wanted":true},{"ref":"@r847868","title":"...","have":40,"wanted":false}],"wantlist":{"complete":true,"wants_read":13,"total_wants":13}}
```

- `wanted` is `true`, `false`, or `null` when it is undecided. Like `owned`, it is an exception to omitted empty fields: `false` and `null` are always present. Only release rows carry it, and under `--full` it is added to each release record.
- On `get versions` and `get releases`, `wanted` comes from the want count Discogs sends on the row itself for the authenticated user (1 or more is `true`), and is `null` on a row that carries none; no wantlist is read, so the document has no `wantlist` object.
- On `search`, `false` is reported only when the whole wantlist was read; after a partial read, a release found in the part read is `true` and every other row is `null`.
- `wantlist` (`search`) is the object `get inventory --in-wantlist` prints: `{"complete": bool, "wants_read": int, "total_wants": int|null}`, plus `stop_reason` (`"max_requests"`, `"rate_limited"`, or `"listing_changed"` with its `hint`) when the read stopped early, and `retry_after` for a 429 that said. A page with no release row has neither `wanted` nor `wantlist`.

## Collection

`get collection --json` is the paginated envelope (see [get collection](commands.md#collection)), one row per copy:

```json
{"pagination":{"page":1,"total_items":250,"total_pages":50},"results":[{"ref":"@r847868","title":"Nine Inch Nails - The Downward Spiral","artists":[{"ref":"@a3857","name":"Nine Inch Nails"}],"year":1994,"label":"Nothing Records","catno":"92346-2","format":"CD (Album)","genres":["Electronic","Rock"],"styles":["Industrial"],"master":"@m3719","folder":"Vinyl","added":"2024-01-04T10:00:00-08:00","rating":4}]}
```

- Rows carry `ref`, `title` (`artist - title`, just the artist when Discogs sent no title), `artists`, `year`, `label`, `catno`, `format`, `genres`, `styles` and `master`, then the copy's `folder` by name (`folder 123` for a folder the folder list does not name), `added` (when it was added to the collection, RFC 3339), `rating` and, with `--fields`, `fields`; `rating` `0` (unrated) is omitted, like any empty field. A record has no `url`. A release owned twice is two rows.
- `artists` lists the release's artist credits in credit order, each `{"ref", "name"}` (`name` alone for a credit with no artist id, `ref` alone for one with no name), with no join words: `title` carries them (`A & B`). `genres` and `styles` are the record's lists, as `--genre` and `--style` match them. `master` is the release's master ref, present when Discogs sends a master id (it does, though its documented example response has none) and omitted for `0`, "no master". Rows with the same `master` belong to that master: different `ref`s are different pressings, and a repeated `ref` is another copy of the same release. All four come from the listing response itself: no request is added.
- These four keys are release data the text row does not show, and they make a row larger: the example row is 335 characters against 208 without them (+127, about 60%), so expect roughly 100 to 130 more characters per row, 10 to 13 KB more per 100-row page. That is still about a quarter of `--full`. An agent that needs only refs can read the text view, which is unchanged.
- `--fields` adds `fields` after `rating`, an object from the field's name to its value, in the order of the field's `position` in your Discogs fields list (ties and fields without one by id): `"fields":{"Media Condition":"VG+","Notes":"Shelf A3"}`. Only fields with a non-empty value are in it, and a copy with none has no `fields` key. A dropdown value that is a Discogs grade name is its short code (`Very Good Plus (VG+)` → `VG+`); any other value is as Discogs sent it, a Notes value with its line breaks kept (the text row reads them as spaces). A `field_id` the list does not name is the key `field 9`, and two fields with one name are `Name (field N)`. It costs one more request (the fields list) and no per-row request. The example row above grows from 335 to 389 characters with those two fields (+54, about 16%), and to 428 with `"Media Condition":"VG+","Sleeve Condition":"VG+","Notes":"Shelf: A2, Position: 3"` (+93, about 28%); a long Notes value adds its length. `--json --full` has no `fields` and is rejected with `--fields` (`invalid_argument`): its records carry `notes` by field id.
- With a filter (`--release-type official` or `unofficial`, `--format`, `--genre`, `--style`, `--year`, `--label`, `--artist`, `--artist-ref`, `--title`) it is a filtered scan: `pagination` carries `filtered`, `capped`, `next_cursor`, and `stop_reason` / `retry_after` when it stopped early, and `total_items` is the whole collection (with `--folder`, that folder), an upper bound on the matches (see [Pagination](#pagination)). `--folder` alone is not a filter: it pages server-side and `total_items` is the folder's own count.
- `--full` prints the records as the SDK normalizes them (`CollectionItem`: `id`, `instance_id`, `folder_id`, `date_added`, `rating`, `notes`, `basic_information`): folders by id, so the folder list is not requested (unless `--folder` needs it to resolve the name).

`get collection --value --json` is the collection's value in your profile's currency, each amount a number: `{"currency":"EUR","minimum":75.5,"median":100.25,"maximum":250.0}`. `--full` is `{"currency":"EUR","value":{"maximum":"€250.00","median":"€100.25","minimum":"€75.50"}}`: the SDK's `CollectionValue` record, its amounts the strings Discogs sent, unparsed.

`get collection --count-by KEY --json` is the count per value (see [--count-by](commands.md#--count-by)), with no `pagination`:

```json
{"count_by":"label","records":12,"without_value":0,"distinct":2,"counts":[{"value":"Nothing Records","ref":"@l647","count":9},{"value":"Self-released","count":3}],"collection":{"complete":true,"records_read":250,"total_records":250}}
```

- `count_by` is the key. `records` is the records counted, after the filters. `without_value` is the records with no value for the key (`0` is kept). `distinct` is the number of distinct values, more than the length of `counts` under `--top`.
- `counts` is ordered largest first, ties by value: `{"value", "count"}`, plus `ref` (`@l…`, `@a…`) for a label or artist group that has an id. `value` is always a string (`"1994"`, `"1990s"`), spelled as in the first record that has it; a label or artist group with an id but no name has its ref as `value`.
- `collection` is the object `--owned` documents (see [Owned rows](#owned-rows)): `complete`, `records_read` (every record read, kept by the filters or not; `0` when the cap was spent before the first page), `total_records` (the collection's size, or the folder's with `--folder`; `null` when no page was read) and, when the read stopped early, `stop_reason` (`"max_requests"`, `"rate_limited"`, or `"listing_changed"` with its `hint`) and, for a 429 that said, `retry_after`. A stopped read's counts are those of the records read, a lower bound after the cap or a 429; after `listing_changed`, of the distinct records read, which can include one removed since its page was cached.
- There is no `--full`: `--count-by --json --full` fails with `invalid_argument`.

`get collection --duplicates release|master --json` is the groups of copies (see [--duplicates](commands.md#--duplicates)), with no `pagination`:

```json
{"duplicates":"master","groups":[{"ref":"@m3719","copies":3,"releases":[{"ref":"@r847868","title":"Nine Inch Nails - The Downward Spiral","year":1994,"label":"Nothing Records","catno":"92346-2","format":"CD (Album)","master":"@m3719","copies":2,"folders":["Vinyl","To Sell"]},{"ref":"@r352665",...,"copies":1,"folders":["Vinyl"]}]}],"records":250,"without_master":4,"collection":{"complete":true,"records_read":250,"total_records":250}}
```

- `duplicates` is the kind. `groups` is ordered by copies, most first. A release group, and each entry of a master group's `releases`, is the [collection row](#collection) of its first copy without `folder`, `added` and `rating`, plus `copies` (how many records) and `folders` (the folders they are in, each once, in the order of the copies); `fields` is there with `--fields`, from the first copy. A master group is `{"ref", "copies", "releases"}`.
- `records` is the records checked, after the filters. `without_master` (master only) is the records with no master, not checked (`0` is kept).
- `collection` is the object `--count-by` prints. When the read stopped early, a group may lack copies and some groups may be missing.
- `--json --full` gives each group as `{"ref", "instances"}`, `instances` being its collection records as the SDK normalizes them (`CollectionItem`), with the other keys unchanged; it reads no folder list (folders are `folder_id`s) unless `--folder` is given, and does not take `--fields`.

`get collection --distinct release|master --json` is every release, or master, once (see [--distinct](commands.md#--distinct)), with no `pagination`:

```json
{"distinct":"master","groups":[{"ref":"@r847868","title":"Nine Inch Nails - The Downward Spiral","year":1994,"label":"Nothing Records","catno":"92346-2","format":"CD (Album)","master":"@m3719","copies":3,"folders":["Vinyl","To Sell"],"releases":["@r847868","@r352665"]},{"ref":"@r...",...,"copies":1,"folders":["Vinyl"],"ungrouped":true}],"records":4,"without_master":1,"collection":{"complete":true,"records_read":250,"total_records":250}}
```

- `distinct` is the kind. `groups` holds every group, in the order of its first matching copy in the collection, so its length is the number of releases (or masters, and releases with none), and `records` the number of copies grouped, after the filters.
- A group is the same row as a `--duplicates` release: the first matching copy's, with `copies`, `folders` and, with `--fields`, `fields`. Its `ref` is that copy's release, also by master.
- By master, `master` is the group's master and `releases` the refs of its releases among the copies. A release with no master has `"ungrouped":true` instead, and is never merged with another. `without_master` (master only) is the number of records with no master (`0` is kept).
- `collection` is the object `--count-by` prints. When `complete` is `false`, a group may lack copies and some groups may be missing, so the counts are not totals.
- `--json --full` gives each group as `{"ref", "instances"}`, as under `--duplicates`: `ref` is the master, or the release for a group by release or with no master.

`get collection --random [N] --json` is the records drawn (see [--random](commands.md#--random)), with no `pagination`:

```json
{"random":{"requested":3,"population":250},"results":[{"ref":"@r847868","title":"Nine Inch Nails - The Downward Spiral","year":1994,"label":"Nothing Records","catno":"92346-2","format":"CD (Album)","folder":"Vinyl","added":"2024-01-04T10:00:00-08:00","rating":4}]}
```

- `random.requested` is N; `random.population` is the number of records drawn from: the collection's size (or the folder's) when unfiltered, otherwise the records the filters kept, so far if the scan stopped. `results` holds `min(N, population)` [collection rows](#collection), in collection order; under `--json --full`, the records as the SDK normalizes them (`CollectionItem`, folders by id).
- A filtered draw adds `collection`, the object `--count-by` prints (`complete`, `records_read`, `total_records`, and `stop_reason` / `retry_after` when the scan stopped early). An unfiltered draw has no `collection`: it never reads the whole collection.

## Stats

`get stats @r... --json` prints one object per release (see [stats](commands.md#stats)); with several refs, a list in ref order, with `{"ref","error"}` items for the refs that failed:

```json
{"ref":"@r847868","title":"The Downward Spiral","artists":[{"ref":"@a3857","name":"Nine Inch Nails"}],"year":1994,"community":{"have":7618,"want":1355,"rating":4.43,"votes":602},"market":{"for_sale":45,"lowest":0.8,"currency":"EUR"}}
```

- `ref`, `title`, `artists` and `year` name the release as `get release` does, and `community` is `get release`'s object (`have`, `want`, `rating`, the average out of 5, and `votes`, how many users rated the release: not votes on the quality of its data), except that `rating` is left out when `votes` is `0`. There is no `url`: use `get release @r... --json` for the link.
- `market` is the release's Marketplace numbers, the object `get wantlist --for-sale` rows carry too: `{"for_sale": int, "lowest": number, "currency": string}`, the copies for sale and the lowest asking price across every condition and location, `currency` being the ISO code Discogs priced it in (the `--currency` asked for, else the account's). Discogs sends `null` for the count and the price when nothing is for sale, and also when the release is blocked from sale; a `null` count is `"for_sale": 0`. `lowest` and `currency` are omitted when Discogs gives no price, so a count with no price is `{"for_sale": 3}`. A release blocked from sale is `{"for_sale": 0, "blocked": true}`; `blocked` appears only then.
- `--json --full` prints `{"release": <the release record>, "marketplace_stats": <the stats record>}`, both as the SDK normalizes them (`num_for_sale` and `lowest_price` `null` as Discogs sent them).

## Version market

Under `get versions --market` (see [--market](commands.md#--market)) each row gets `market`, the object [`get stats`](#stats) prints, after `owned` and `wanted` when those flags are given, and the document gets `market_read` next to `pagination`:

```json
{"pagination":{"page":1,"total_items":182,"total_pages":91},"results":[{"ref":"@r847868","title":"The Downward Spiral","released":"1994","country":"US","label":"Nothing Records","catno":"92346-2","format":"CD, Album","have":7621,"want":1354,"market":{"for_sale":45,"lowest":0.79,"currency":"EUR"}},{"ref":"@r352665","title":"The Downward Spiral","released":"2004","country":"US","label":"Interscope Records","catno":"B0003739-36","format":"Album, Deluxe Edition, Remastered","have":1978,"want":735,"market":null}],"market_read":{"complete":false,"rows_read":1,"rows":2,"stop_reason":"max_requests"},"position":1,"ref":"@m3719","stop_reason":"max_requests"}
```

- `market` is `{"for_sale": int, "lowest": number, "currency": string}` (`lowest` and `currency` omitted without a price, `"blocked": true` added for a release blocked from sale), or `null` for a row whose lookup was not sent: `--max-requests` or a 429 stopped the lookups first. `null` is unchecked, not "nothing for sale", which is `{"for_sale": 0}`.
- `market_read` is `{"complete", "rows_read", "rows"}`: whether every row was checked, how many were, and how many the page holds. When the lookups stopped short it adds `stop_reason` (`"max_requests"` or `"rate_limited"`) and, for a 429 that said when to retry, `retry_after` in seconds.
- Under `--cached`, a row whose stats are not cached has no `market` and an `error` (`{"code":"cache_miss","message":"Not cached: GET /marketplace/stats/847868","hint":"..."}`), and the command exits 1; it counts in `rows_read`.
- `--full` adds `market` to each version record the same way, and `market_read` to the document.

## Wantlist

`get wantlist --json` is the paginated envelope (see [get wantlist](commands.md#wantlist)):

```json
{"pagination":{"page":1,"total_items":150,"total_pages":30},"results":[{"ref":"@r847868","title":"Nine Inch Nails - The Downward Spiral","year":1994,"label":"Nothing Records","catno":"92346-2","format":"CD (Album)","notes":"Sealed only","rating":4}]}
```

- Rows carry `ref`, `title` (`artist - title`, just the artist when Discogs sent no title), `year`, `label`, `catno` and `format`, plus `notes` and `rating` when set; `rating` `0` (unrated) is omitted, like any empty field. A want has no `url`.
- `--full` prints the want records as the SDK normalizes them: `id`, `basic_information`, `notes`, `rating`, `resource_url`.

With `--for-sale` (a filtered scan, so `pagination` carries `filtered`, `capped`, `next_cursor`, and `stop_reason` / `retry_after` when it stopped early; see [Pagination](#pagination)) each kept row adds `market`, the object [`get stats`](#stats) prints:

```json
{"pagination":{"page":1,"total_items":10,"total_pages":1,"filtered":true,"capped":false,"next_cursor":null},"results":[{"ref":"@r847868","title":"Nine Inch Nails - The Downward Spiral","year":1994,"label":"Nothing Records","catno":"92346-2","format":"CD (Album)","notes":"Sealed only","rating":4,"market":{"for_sale":3,"lowest":12.5,"currency":"EUR"}}]}
```

- `market` is `{"for_sale": int, "lowest": number, "currency": string}`: copies on sale and the lowest asking price across every condition and location, in the `--currency` asked for. `lowest` and `currency` are omitted when Discogs gives no price. Condition, sleeve condition, seller location and shipping are not available: the API lists no individual copies.
- `total_items` is the whole wantlist, not the number for sale; `capped: true` with `stop_reason: "max_requests"` or `"rate_limited"` means more wants remain unchecked, and `next_cursor` continues from the first one.
- Under `--cached`, a want whose stats are not cached is a row with no `market` and `error: {"code":"cache_miss","message":"Not cached: GET /marketplace/stats/5","hint":"..."}`, and the command exits 1. It was not checked: do not read it as not for sale. `--full` keeps the `error` and adds `market` to the want records the same way.

## Inventory

`get inventory <username> --json` is the paginated envelope (see [get inventory](commands.md#inventory)), one row per listing:

```json
{"pagination":{"page":1,"total_items":300,"total_pages":60},"results":[{"listing":3254229818,"ref":"@r847868","title":"Nine Inch Nails - The Downward Spiral","format":"CD, Album","condition":"NM","sleeve":"VG+","price":12.5,"currency":"USD","ships_from":"Germany","listed":"2024-09-18T07:13:38-07:00","status":"For Sale","url":"https://www.discogs.com/sell/item/3254229818"}]}
```

- Rows carry `listing` (the listing's id), `ref` (the release's), `title` (`artist - title`), `format`, `condition` and `sleeve` (short codes: `M`, `NM`, `VG+`, `VG`, `G+`, `G`, `F`, `P`; a sleeve that is no grade is as Discogs sent it, `"Not Graded"`), `price` (a number) with its `currency` (ISO code), `ships_from`, `listed` (RFC 3339, as Discogs sends it, which is US Pacific time, not the seller's), `status` (`For Sale`, or another status such as `Draft`, `Expired` or `Sold`, which Discogs sends only to the listing's seller) and `url` (the listing's page, `https://www.discogs.com/sell/item/<id>`). Empty fields are omitted, so a listing with no release id has no `ref`.
- With `--owned`, each row gets `owned` (`null` for a listing with no release id) and the document gets `collection`, exactly as in [Owned rows](#owned-rows); the copies are looked up by the listing's release id, never the listing's own id.
- With a filter (`--condition`, `--sleeve`, `--ships-from`, `--max-price`, `--in-wantlist`) it is a filtered scan: `pagination` carries `filtered`, `capped`, `next_cursor`, and `stop_reason` / `retry_after` when it stopped early, and `total_items` is the seller's whole inventory, an upper bound on the matches (see [Pagination](#pagination)). With `--max-price`, `pagination` also carries `skipped_currency`, the number of listings that passed every other filter but were priced in another currency than `--currency` (in the part this run scanned), `0` included; a listing with no price is dropped and not counted.
- With `--in-wantlist`, the document has a top-level `wantlist` object: `{"complete":true,"wants_read":150,"total_wants":150}` after a full read of your wantlist. When that read stopped (`--max-requests` or a 429) it is `{"complete":false,"wants_read":100,"total_wants":150,"stop_reason":"max_requests"}` (`"rate_limited"` plus `retry_after` for a 429, `"listing_changed"` plus its `hint` for a wantlist that changed between pages), no listing is scanned, and the document is `"results":[]` with `pagination` `{"page":1,"total_items":null,"total_pages":null,"filtered":true,"capped":true,"next_cursor":"1:0","stop_reason":"max_requests"}` (`next_cursor` is the cursor asked for, so continuing reads the wants already cached; `null` after `listing_changed`, since continuing would replay the same cached wants: rerun with `--fresh`). An empty wantlist read whole is `{"complete":true,"wants_read":0,"total_wants":0}`: only the first inventory page is read, for the totals, and the document is `"results":[]` with a complete `pagination` (`"capped":false`, `"next_cursor":null`, `total_items` the seller's listings). When `--max-requests` leaves no send for that page, `wantlist` is still complete but `pagination` is the capped one above, with `total_items: null` and the cursor asked for.
- `--full` prints the listings as the SDK normalizes them (`Listing`: `id`, `condition`, `sleeve_condition`, `price`, `original_price`, `shipping_price`, `ships_from`, `posted`, `release`, `seller`, ...); `shipping_price` is `null` because Discogs sends an empty one on listings today.

## Lists

`get lists --json` is the paginated envelope (see [lists and list](commands.md#lists-and-list)):

```json
{"pagination":{"page":1,"total_items":7,"total_pages":2},"results":[{"id":123,"name":"Pressings","description":"The best pressings.","public":false,"added":"2016-05-31T10:30:51-07:00","changed":"2016-06-01T20:00:00-07:00","url":"https://www.discogs.com/lists/Pressings/123"}]}
```

- Rows carry `id` (what `get list` takes), `name`, `description` (markup converted), `public` (kept when `false`), `added` and `changed` (RFC 3339 timestamps, as `--full` gives them), and `url`. Discogs sends no item count.
- `--full` prints the list records as the SDK normalizes them: `id`, `name`, `description`, `public`, `date_added`, `date_changed`, `uri`, `resource_url`.

`get list <id> --json` is one document per list (a JSON list of them, with `{"ref","error"}` items for failures, when several ids are given):

```json
{"id":123,"name":"Pressings","description":"The best pressings of @a3857.","public":false,"url":"https://www.discogs.com/lists/Pressings/123","items":[{"ref":"@r847868","title":"Nine Inch Nails - The Downward Spiral","comment":"check the matrix"},{"ref":"@l647","title":"Nothing Records"}]}
```

- Each item carries `ref` (`@r`, `@m`, `@a` or `@l`, from its type), `title` (Discogs' `display_title`) and `comment` when set, exactly as Discogs sent it. An item of a type with no ref prefix carries `id` and `type` instead of `ref`. An item has no `url`.
- `--full` prints the list record as the SDK normalizes it, its `items` with `display_title`, `comment`, `uri`, `resource_url` and `image_url`.
- A list with no items has no `items` key, like any empty field.

## Master year

`get release --master-year --json` adds `master_year` right after `master` (see [release](commands.md#release)):

```json
{"ref":"@r352665","title":"...","master":"@m3719","master_year":1994,...}
```

- When the master was not read, `master_year` is absent and `master_year_error` takes its place: `{"code":"cache_miss","message":"Not cached: GET /masters/3719",...}` under `--cached`, or `"code":"not_found"` for a deleted master, the [error object](errors.md#errors-under---json) of every other failure. The release document is complete either way.
- A release with no master, or a master year Discogs does not know, has neither key.
- `--json --full` adds a top-level `master_year` (or `master_year_error`) beside the release record's own keys, as `get price --full` adds `marketplace_stats`.
- Without `--master-year`, neither key appears in any shape.

## --full

```bash
agent-discogs get release @r352665 --json            # projection
agent-discogs get release @r352665 --json -v         # plus notes, credits, identifiers, companies, and image URLs
agent-discogs get release @r352665 --json --include notes --include companies   # plus those two only
agent-discogs get release @r352665 --json --full     # the complete record, when you need a field the projection drops
agent-discogs get credits @r352665 --json --full     # complete release credits, plus track_credits: [{position, title, extra_artists}]
```

`--full` prints the complete record as the SDK normalizes it, not byte-for-byte what Discogs sends:

- field names are consistent (`catalog_number` for `catno`, `extra_artists` for `extraartists`, `name_variation` for `anv`, a track's `type` for `type_`);
- a search result's `uri` is absolute (`https://www.discogs.com/release/1`, not `/release/1`);
- timestamps are RFC 3339 with an offset (`"date_added":"2005-01-03T23:17:26-08:00"`), and a timestamp that is absent or does not parse is `null`.

Fields the SDK does not model appear as Discogs sends them. Unlike the projection, `--full` keeps empty fields, as `null` when unset.

## JSON Lines (--jsonl)

`get` with refs, `tracks` and `price` accept `--jsonl` in place of `--json`: one JSON object per line, one line per ref in the order given, each written and flushed as soon as its ref ends (none past the ref at which `--max-requests` ran out). A caller reads the first result while the later refs are still being looked up, and the lines already written stay valid if the run is interrupted ([`--resume`](#resuming-a-run---resume) finishes it). One ref gets one line in the same format, success or failure.

```bash
agent-discogs tracks @r847868 999999999 --jsonl
```

```
{"kind":"result","position":1,"ref":"@r847868","result":{"ref":"@r847868",...}}
{"kind":"error","position":2,"ref":"999999999","error":{"code":"not_found","message":"Tracklist 999999999 not found.",...}}
```

Every record has `kind`, `position` (from 1, so a ref given twice has two positions) and `ref`, the argument as typed:

- **`result`**: `result` holds the ref's `--json` document, exactly as `--json` prints it for that ref, without the keys `--json` adds for a stop, which the record itself carries (with `--full`, the `--full` document: [--full](#--full)).
- **`incomplete`**: work the command did not finish for this ref, with `stop_reason`. A listing that stopped short keeps its partial document in `result`, and `stop_reason` repeats the document's own (`max_requests`, `rate_limited` or `listing_changed`: [Pagination](#pagination)); a `get versions --market` row not in the cache under `--cached` gives `cache_miss` (the row carries its error, as with `--json`). When `--max-requests` runs out, the record of that ref is the last one, with `result` when there is a document to keep: a client-side scan always has one, its `pagination` holding the cursor to continue from even when the scan read no page. An interruption (Ctrl-C) writes one record with `"stop_reason":"interrupted"` and no `result` for each ref not done, then exits 130.
- **`error`**: `error` holds the error object a `--json` list gives the ref (`code`, `message`, `hint` ...: [Errors under --json](errors.md#errors-under---json)). The later refs still run.

The exit status is the one `--json` gives: 1 when a ref failed (an `error` record, or a `cache_miss`), 0 otherwise, a stopped listing included. An error of the whole command, such as a rejected flag, is the usual `{"error":{...}}` envelope on one line, with no `kind`, and no record follows.

`--progress` adds a line on stderr after each record, off by default: `progress 2/5 @r...: error (not_found)`, `progress 1/1 @a...: incomplete (max_requests)`. The `interrupted` records get no line, and a Ctrl-C can also cut the line of the record written just before it. stdout holds only the records, and the budget footer and the `--debug` panel stay on stderr.

`--jsonl` costs what `--json` costs. It takes the place of `--json` (the two are rejected together), only on a noun that takes refs, and `--progress` needs it ([Flags per noun](commands.md#flags-per-noun); the messages are in [Errors under --json](errors.md#errors-under---json)). Like `--json`, it turns color off.

## Resuming a run (--resume)

`--resume FILE`, only with `--jsonl`, keeps the run in `FILE` so that the same command can finish it after an interruption, a kill or a `--max-requests` stop. Without the flag, no saved run is read or written.

```bash
agent-discogs get stats @r847868 @r352665 @r847868 --jsonl --resume run.jsonl --max-requests 4
```

Run the same command again until it says `nothing left to run` on stderr: every input then has its final record, and that command sends and prints nothing else. Until then, what ended a command says what to do next:

| What ended it | What to do |
|---|---|
| Exit 2 with nothing on stdout, or an `{"error":{...}}` envelope with no `kind` | An error of the whole command, not of an input. Fix it before going on: the option, the credentials, or a `FILE` it cannot use (wait when another command has it open). The records printed before the envelope stay valid. |
| An `error` record | That input failed, which finishes it, and the later ones still ran. The same command does not repeat it: see [Retrying failures](#retrying-failures). |
| `interrupted`, exit 130 | An interruption. Run the same command again, as after a kill, which prints nothing. |
| `max_requests` | The cap. Run the same command again: what it read is cached, so the next one reads further at the same cap, even when it stops at the same input. Under `--fresh`, or once the cache has expired or is past the limit of [`--max-age`](caching-and-budget.md#limiting-age-with---max-age), it starts that input from nothing: when a command finishes no input, raise the cap. |
| `rate_limited` | Run the same command again once `retry_after`, or 60 seconds without one, is over. |
| `cache_miss` | A `get versions --market` row missing from the cache under `--cached`. Have another command cache it first. |
| `listing_changed` | Run `agent-discogs cache clear`, or wait until the cached pages expire (adding `--fresh`, as its hint says, makes another run). For a run under `--cached`, then run its command once without `--cached` and `--resume`, which caches the list again. |

Never judge progress by the number of lines printed: the last one can be an unfinished input. When the change an input needs is not possible, such as a higher cap under `--fresh`, stop there and report the inputs with no `result` or `error` as unfinished: the same command would stop at the same place.

- **What runs.** With no `FILE`, or an empty one, everything. Otherwise only the inputs `FILE` has no `result` or `error` for, in order and at their original positions; a ref given twice is two inputs. A finished input is never looked up again, whatever the cache holds. An `incomplete` one starts over, a listing from where the command starts it (`--page`, `--after`), not from its partial result: what is still cached is free.
- **What is printed.** On stdout, only the records of this command. On stderr, when `FILE` holds finished inputs, `resume: 3 of 5 inputs done, 1 of them failed; continuing at input 4, @r352665`. The exit status is that of the whole run: 1 when an input failed, in an earlier command too.
- **What must stay the same.** The noun, every input and its order, and each option that changes a result: the noun's own flags, `--full`, `--cached`, `--fresh` and `--max-age`. A `FILE` of another command is refused before any request, naming the difference ([Errors under --json](errors.md#errors-under---json)). `--max-requests`, `--wait`, `--progress`, `--debug`, `--budget-json` and `--color` may change from one command to the next. The account is not recorded, so nothing checks it: keep the same one for the whole run, its retry copy included.
- **What `FILE` holds.** JSON Lines: first the run, `{"kind":"run","version":1,"noun":"stats","refs":[...],"options":{...}}`, then each record as printed, but for the `interrupted` ones. It holds no credential, but it does hold the results, your own copies and notes included. Each record goes to `FILE` before stdout; never redirect stdout to it.
- **Who can read it.** `--resume` makes a new `FILE` with mode `0600`: nobody but its owner can read or write it, even under a umask that lets others. It never changes the permissions of an existing one: `chmod 600 run.jsonl` makes one from another version private. Windows has no such modes, so there a new file gets the permissions of its folder.
- **One command at a time.** A command holds `FILE` from before it reads it until it has closed it. Another one on the same `FILE` fails at once with `invalid_argument`, before any request and with `FILE` unchanged ([A --resume file that cannot be used](errors.md#a---resume-file-that-cannot-be-used)). The lock goes with the process, so a kill leaves nothing to unlock. It stops other `--resume` commands, not an editor or a script. A file system that has no locks is refused, which can leave a new `FILE` behind, empty: delete it. One shared between machines may not see a command on another machine: keep `FILE` on a local disk.
- **A regular file.** A symbolic link, a directory, a named pipe or a device is refused.

The results of the whole run are in `FILE`, at most one final record per position. Leave out the `incomplete` ones, which are never a final answer, and the first line:

```bash
jq -c -s 'map(select(.kind == "result" or .kind == "error")) | sort_by(.position)[]' run.jsonl
```

### Retrying failures

An `error` ends its input, so a rerun does not repeat it. Retry it at most once, in a copy, so that `run.jsonl` keeps what happened:

1. Finish the run first: repeat its command until `nothing left to run`.
2. Copy it without the failures a retry can fix, with [jq](https://jqlang.org/) 1.6 or later in a POSIX shell. `mktemp` always creates a new file, which only its owner can read where the system has file modes, and the last part prints its name, for a shell that no longer has `$copy`:

   ```bash
   copy=$(mktemp retry.XXXXXX) && jq -rR 'select((fromjson? // {}).error // {} | if has("retryable") then .retryable else (.status | tostring | startswith("5")) or (.code | IN("rate_limited", "bad_response", "connection_error")) and (.hint | test("will not help|No credentials") | not) end | not)' run.jsonl > "$copy" && echo "$copy"
   ```

3. Wait for the longest `retry_after` of those failures, or 60 seconds when a `rate_limited` one has none. Then resume the copy with the same command, account and options, until `nothing left to run`:

   ```bash
   agent-discogs --wait get stats @r847868 @r352665 @r847868 --jsonl --resume "$copy"
   ```

The command leaves out the failures whose [`error.retryable`](errors.md#whether-a-retry-can-help) is `true`. A record written by a version before 0.8.0 has no `retryable`, nor does an error it is unknown for: the command then leaves out a `rate_limited`, `bad_response` or `connection_error`, unless the hint says that retrying will not help or that no credentials are set, and any error with a 5xx `status`.

Every other line is copied as it is, so only the positions of those failures run again: a success, another position of the same ref and any other failure stay done. When nothing was left out, the command says `nothing left to run` at once. Do not copy the copy to try again: an input that fails twice needs something else than a retry.

The copy keeps the failures a retry does not help, and those nothing says it would:

- `invalid_argument`: the input itself must change;
- `not_found`: check the ref, whether the credentials can see it (a private list), and what else the command looks up (`--market` reads each row's release);
- any other: do what its hint says first.

Once the cause is fixed, such as a corrected ref or new credentials, run those refs as another run, with its own `FILE`.

### A damaged file

A kill or a full disk can cut the last line short. The next command drops that part and runs its input again, and says so on stderr. Any other line that is not a record of this run, one with a key given twice in an object or a bare `NaN`, `Infinity` or `-Infinity` included, is refused by number, before any request and with `FILE` unchanged: delete the line to run its input again. A `FILE` whose first line is damaged, or that is no run at all, cannot be continued: delete it, or pass another one.

## Non-ASCII and control characters

On a UTF-8 stdout, non-ASCII text is written as is (`"title":"無罪モラトリアム"`), which keeps Japanese, Cyrillic, or accented titles short. On any other stdout encoding, it is written as `\uXXXX` escapes so the document stays valid.

Either way, C1 controls (U+0080–U+009F), bidi controls (U+061C, U+200E, U+200F, U+202A–U+202E, U+2066–U+2069), U+2028/U+2029, zero-width and other invisible characters (U+200B–U+200D, U+2060–U+206F, U+FEFF), the tag characters (U+E0000–U+E007F), and lone surrogates are always escaped. A character above U+FFFF is written as its `\uXXXX\uXXXX` surrogate pair (U+E0041 as `\udb40\udc41`). The escaping is lossless: `json.loads` returns every string unchanged.
