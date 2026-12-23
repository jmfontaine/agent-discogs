# Search Patterns

## Type-Specific Strategies

### Finding a specific album pressing
```bash
# Start broad, narrow with filters
agent-discogs search release "The Downward Spiral" --year 1994 --country US
agent-discogs search release "The Downward Spiral" --format "Vinyl" --label "Nothing Records"
```

### Finding an artist or a label
```bash
# The type avoids release noise
agent-discogs search artist "Nine Inch Nails"
agent-discogs search label "Nothing Records"
```

### Finding all pressings of an album
```bash
# Search for the master, then explore versions
agent-discogs search master "The Downward Spiral"
agent-discogs get versions @m3719
```

### Finding the newest additions
```bash
# Release searches only; newest-added first
agent-discogs search release --artist "Nine Inch Nails" --sort date_added --desc
```

`date_added` is undocumented (Discogs lists no sort keys for search): the `--sort` row under [search](commands.md#search) says which searches take it and what happens if Discogs drops it. Check the dates before trusting the order.

### Releases (or unofficial releases) added since a date
```bash
# Everything added in the last 3 months, newest first
agent-discogs search release --artist "Nine Inch Nails" --release-type all --added-since 2026-07-08 --max-requests 60
# Unofficial releases (bootlegs, counterfeits, pirates) added in the last 12 months: Discogs filters them, so only unofficial releases are looked up
agent-discogs search release --artist "Nine Inch Nails" --release-type unofficial --added-since 2025-10-09
```

`--added-since` is experimental; its cost, the `--max-requests` cap and its failures are under [`--added-since`](commands.md#search). It is complete only while Discogs keeps the order it walks. It misses releases where the artist has only track-level or secondary credits (`artist=` does not match them) and, under `--release-type unofficial`, unofficial releases not tagged "Unofficial Release"; for bootlegs only, see the `--release-type` row there.

## Filter Combinations

Effective filter combinations for narrowing results:

| Goal | Filters |
|------|---------|
| Original pressing | `--year <original-year> --country <origin-country>` |
| Specific format | `--format "Vinyl"` or `--format "CD"` |
| Label + catalog | `--label "Nothing Records" --catno "INT-92346"` |
| Region-specific | `--country US` or `--country UK` or `--country Japan` |
| Genre exploration | `--genre "Electronic" --style "Industrial"` (Electronic requires a style) |

## Catalog Number, Barcode and Runout Searches

`search release --catno "INT-92346"` and `search release --barcode "606949235024"` are the most precise searches. `--barcode` matches identifier text, runout etchings included: how to type it and confirm a match is in the pressings skill's `references/pressings-guide.md`.

## Credit, Track and Title Searches

```bash
agent-discogs search release --credit "Rudy Van Gelder" --artist "Horace Silver"   # what an engineer worked on
agent-discogs search release --track "So What" --artist "Miles Davis"   # a track title, not every field
agent-discogs search release --title "Kind of Blue"   # not artists or labels of that name
agent-discogs search artist --anv "Trane"   # artists credited under that name variation
```

`--credit` is broad: quoting the name does not make it a phrase match and a role word (`"Rudy Van Gelder Engineer"`) returns nothing, so narrow it with `--artist`, `--genre`, `--format` or `--year`. `get releases @a... --role Engineer` can match nothing (discography rows carry few roles); `get credits @r...` shows who did what on one release. Discogs answers a filter it cannot match with an empty page, so `--credit` or `--track` on `search artist|label` and `--anv` on `search release|master|label` fail with `invalid_argument` before any request.

## Handling Ambiguous Results

A popular album has hundreds of pressings: add a year, country or format filter, or find its master (`search master`) and compare with `get versions` and its filters.

## Page Size and Completion

`--limit` takes 1-100 (default 5). What a larger one saves depends on the listing (counts without `--fresh`, which sends every page again):

| Listing | `--limit` |
|---|---|
| A sample of any listing, or one row to pick | the default, 10 or 20 |
| Every row of a list Discogs pages: `search artist` or `label`, `search` with `--release-type all`, or with `unofficial` and no `--format`, and a `get` listing without a client-side filter | `100`: each page is a request, so 32 matches take 1 request instead of 7 |
| Every match of a [client-side scan](commands.md#client-side-scans), the default `--release-type official` included | `100` saves commands, not requests: the scan reads 100 rows a request at any `--limit`. 32 official matches on one such page take 7 commands at 5 and 1 at 100, 1 request either way |
| `get versions --market`, `get wantlist --for-sale` | only the rows needed: each row shown, or want checked, is its own request, at any page size |
| `--added-since` | leave it out: the whole window is read whatever it is, and `--limit` only cuts the rows shown |

**Read on until the list ends.** Run the printed `Next page:` / `Continue scan:` command until none is printed; with `--json`, until `page` reaches `total_pages`, or on a filtered list until `next_cursor` is `null`. The number of rows says nothing:

| Result | Meaning |
|---|---|
| Few or no rows, and a command to continue | Unfinished: a scan stopped by `--max-requests` or a 429 (`stop_reason` in JSON), or a page that lost repeated rows. Continue; it is no "none found". When the header asks for a higher `--max-requests` (`--fresh` repeats its first requests), raise it or drop `--fresh`: the same command would stop at the same place |
| A stop note (`stop_reason`) and nothing to continue | Unfinished too: a list read before the scan changed meanwhile. Do what the note says |
| Nothing to continue, no stop note | Finished. Nothing matches only if no page had a row: the last page of a scan can be empty after pages with matches |
| `--added-since` with `complete: true` (text: no `Stopped at` note) | Finished: `total` counts every match in the window, and `0` is the answer for those filters and that `--release-type` (`official` when not given). Running it again to check adds nothing. `boundary` names the older release that ended it; without one, the search ran out of results. `results` shorter than `total` was cut by `--limit`: rerun without it for the rest, read from the cache |
| `--added-since` with `complete: false` | Unfinished, even with `total: 0`: run it again, the lookups already made being cached, or raise `--max-requests` (the only way under `--fresh`, which repeats the same lookups). A 429 fails the command instead |

**Look wider only on purpose.** After a finished empty search, simplify the query, drop one filter (`--country`, then `--year`), pass `--release-type all`, or move `--added-since` back when the question allows it, and name the change in the answer: "none from the US; without the country, 3".

- Discogs pages no further than 10,000 results: narrow a broader query with filters.
- `--page N` works on lists Discogs pages; a scan takes the `--after` cursor of its printed command. Its `≤N` total counts the rows before the filter, not the matches.
