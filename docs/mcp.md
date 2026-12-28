# MCP server

`agent-discogs mcp serve` is a local [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server. An MCP client starts it as a child process, writes messages to its stdin and reads answers from its stdout. It opens no network port and never asks for input.

An agent that can run shell commands does not need it: the commands print less, and `agent-discogs skills get core` explains them. The server is for clients that only speak MCP.

The server only reads. Ask it for the available tools and their input schemas.

## Install

The server needs the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), which the extra `mcp` adds. The commands work without it.

```bash
pipx install "agent-discogs[mcp]"
uv tool install "agent-discogs[mcp]"
pip install "agent-discogs[mcp]"
```

To add it to an existing pipx installation, run `pipx install --force "agent-discogs[mcp]"`. The Homebrew formula does not include the extra: use pipx or uv for the server.

Without the extra, `mcp serve` exits 1 with [a message that says how to install it](errors.md#mcp-serve-without-its-extra).

## Set up a client

Most clients read a JSON configuration with an `mcpServers` object. For an installed agent-discogs:

```json
{
  "mcpServers": {
    "discogs": {
      "command": "agent-discogs",
      "args": ["mcp", "serve"]
    }
  }
}
```

A client started from the desktop may not find a program on your shell's `PATH`. Then give the full path, which `command -v agent-discogs` prints.

`uvx` and `pipx run` start the same command without an installation:

```json
{
  "mcpServers": {
    "discogs": {
      "command": "uvx",
      "args": ["--from", "agent-discogs[mcp]", "agent-discogs", "mcp", "serve"]
    }
  }
}
```

For pipx, the command is `pipx` and the arguments are `run`, `--spec`, `agent-discogs[mcp]`, `agent-discogs`, `mcp`, `serve`.

## What the server does with its streams

- **stdout** carries protocol messages only. While the server runs, any other output of the process goes to stderr.
- **stdin** carries the client's messages. When the client closes it, the server stops and exits 0. Ctrl-C stops it too.
- **stderr** carries log lines, such as a warning about a malformed message. It is not a sign of failure.

Starting the server and discovering it reads no credentials and no cache, and sends nothing to Discogs. A lookup uses the same [credentials](../README.md#authentication) and the same [cache](caching-and-budget.md) as the commands. No tool takes credentials, logs in, or clears the cache: the user does that with the commands.

`mcp serve` takes no [global option](errors.md#a-global-option-with-mcp-serve). Under `AGENT_DISCOGS_DEBUG=1` it prints no debug panel, so a shell that exports it for the other commands does no harm.

## Tools

Every tool but `get_guide` is a lookup in Discogs. [What every tool takes](#what-every-tool-takes) and [what every tool answers](#what-every-tool-answers) are about the lookups.

### get_guide

Reads the research guides that come with the server: which tool answers what, how to read a list to its end, what a match or a price proves, and when to warn the user about [Discogs' terms](responsible-use.md).

| Argument | Type | Meaning |
|---|---|---|
| `guide` | string | The guide to read, such as `core`. Without it, the answer is the list of the guides and their references, each with what it is for. |
| `reference` | string | A reference of that guide, to read in place of it. It needs `guide`. |

With `{"guide": "pressings", "reference": "pressings-guide"}` it answers with the rules for matching a copy to an edition. The answer is Markdown text alone, without structured content.

The server's instructions tell an agent when to load a guide, so you do not have to ask for one. A simple lookup needs none.

- The guides belong to the installed version. Upgrading agent-discogs upgrades them.
- They give the same research advice and the same warnings as the guides that `agent-discogs skills list` names, but their examples are calls to these tools.
- They say which steps this server cannot do: read the [collector profile](commands.md#profile), save [backups](backups.md), set credentials, clear the cache, or publish feedback. You do those in a terminal or in a browser.

It reads no credentials, opens no cache and sends nothing to Discogs. It looks a name up in its list and in no other place, so it cannot read another file, your profile and your backups included. An unknown name is an `invalid_argument` that lists the names there are.

### get_details

Reads releases, masters, artists and labels, in any mix.

| Argument | Type | Meaning |
|---|---|---|
| `refs` | list of 1 to 50 strings, required | What to read: `@r847868` is a release, `@m3719` a master, `@a3857` an artist and `@l647` a label. A ref may repeat. A number without its prefix is refused: it does not say what it names. |
| `include` | list of `"notes"`, `"credits"`, `"identifiers"`, `"companies"`, `"images"` | More of each release, at no extra request. `images` are links: the server fetches none. |
| `master_year` | boolean | The year of each release's master, as `master_year`. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` is 10 by default, and 1 is enough to go on, or 2 with `master_year`. |

`include` and `master_year` are for releases. With one of them, a ref to anything else refuses the whole call before anything is sent: read the masters, artists and labels in another call.

A ref costs one request, or none when the cache has it. `master_year` adds one for a release that has a master. A call that needs more requests than its cap stops, and `next` holds the call for the refs that are left. The refs after the one that needed another request are not read, not even cached ones.

A call also stops at the first ref that Discogs refuses for its rate limit, even when that is its last one. The ref has its `error` in `results`, `complete` is false, and `next` holds that ref again and those after it, cached ones included.

A call with `{"refs": ["@r847868", "@m3719"]}` answers:

```json
{
  "results": [
    {
      "position": 1,
      "ref": "@r847868",
      "status": "found",
      "release": {"ref": "@r847868", "title": "The Downward Spiral", "year": 1994}
    },
    {
      "position": 2,
      "ref": "@m3719",
      "status": "found",
      "master": {"ref": "@m3719", "title": "The Downward Spiral", "year": 1994}
    }
  ],
  "page": null,
  "complete": true,
  "stop": null,
  "next": null,
  "error": null,
  "cost": {
    "requests": 2,
    "cache_hits": 0,
    "cache_misses": 0,
    "cache_stale": 0,
    "oldest_cache_hit_seconds": null,
    "rate_limited": 0,
    "remaining": 58,
    "limit": 60,
    "retry_after": null
  }
}
```

The example shortens both documents. They are those that `get release`, `get master`, `get artist` and `get label` print with `--json` for the same ref ([JSON output](json-output.md)), with [`--include`](json-output.md#companies-and-images) and `--master-year` too. So `profile` and `notes` are plain text without Discogs' markup, and a long `profile` is cut. Half of a surrogate pair, which is no character, becomes `?`.

`results` has one entry per ref that was read, in the order of `refs`, a repeated ref included. `position` counts from 1. An entry whose `status` is `found` has `release`, `master`, `artist` or `label`, as its ref says. One that is `failed` has an `error`, and does not affect the others.

What is absent and what failed are not the same:

- A field that Discogs has no value for is left out, one that `include` or `master_year` asked for too: a release without images has no `images`, and one without a master no `master_year`.
- When the master is gone from Discogs, or the cache does not have it under `cached`, the release is there with a `master_year_error`, which has the fields of an [`error`](#errors). Any other failure on the master fails the ref.

A call that stops at its cap keeps what it read and says how to go on. With `{"refs": ["@r847868", "@r352665"], "max_requests": 1}` and nothing cached, `results` has the first release only, and the answer has:

```json
{
  "complete": false,
  "stop": {
    "reason": "max_requests",
    "advice": "The request cap of this call is spent. A higher `max_requests` reads more in one call. Call the tool in `next` to go on.",
    "retry_after": null
  },
  "next": {
    "tool": "get_details",
    "arguments": {"max_requests": 1, "refs": ["@r352665"]}
  }
}
```

When the cap is spent between a release and its master, that release is not in `results`: `next` starts with it. That call takes it from the cache, unless `cache` is `fresh` or it is older than `max_age_seconds` by then.

### get_tracklist

Reads the tracks of releases, and nothing else of them, for an answer that is much shorter than that of `get_details`.

| Argument | Type | Meaning |
|---|---|---|
| `refs` | list of 1 to 50 strings, required | Release refs, such as `@r847868`. A ref may repeat. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` is 10 by default, and 1 is enough to go on. |

A release costs one request, or none when the cache has it, as after `get_details`. A call stops and goes on [as `get_details` does](#get_details), and its `results` have the same shape. With `{"refs": ["@r847868", "@m3719"]}` they are:

```json
{
  "results": [
    {
      "position": 1,
      "ref": "@r847868",
      "status": "found",
      "release": {
        "ref": "@r847868",
        "title": "The Downward Spiral",
        "tracklist": [{"pos": "1", "title": "Mr. Self Destruct", "duration": "4:30"}]
      }
    },
    {
      "position": 2,
      "ref": "@m3719",
      "status": "failed",
      "error": {
        "code": "invalid_argument",
        "message": "@m3719 is another kind of ref: this lookup takes release refs (@r...).",
        "advice": "Nothing was sent for it. Pass release refs (@r...).",
        "retryable": null,
        "retry_after": null
      }
    }
  ]
}
```

The example shortens the tracklist. A row has a `pos`, a `title`, a `duration` and `artists` of its own, each only when Discogs has it. A row with `"type": "heading"` is a title between the tracks. One with `"type": "index"` is a work in parts, such as a suite, and has them in `sub_tracks`. A release without tracks has no `tracklist`. For the tracks of a master, use `get_details`.

### search

Finds releases, masters, artists and labels, one page at a time. It answers what [`search --json`](commands.md#search) prints, and that section says what each filter matches.

| Argument | Type | Meaning |
|---|---|---|
| `query` | string | Words to look for in any field. |
| `type` | `"release"`, `"master"`, `"artist"` or `"label"` | What to find. Results of every type without it. |
| `artist`, `title`, `label`, `catno`, `barcode`, `year`, `country`, `format`, `genre`, `style`, `track`, `credit`, `anv` | string | The filters. `track` and `credit` are not for artists or labels, and `anv` is for artists or for every type. |
| `release_type` | `"official"` (default), `"unofficial"` or `"all"` | Which releases and masters to keep. Without effect on artists and labels. |
| `sort`, `desc` | `"date_added"`, boolean | The order in which releases were added to Discogs, and the newest first. Only with `type` `release`. |
| `added_since` | day, `YYYY-MM-DD` | [Only the releases added since then](#releases-added-since-a-day). |
| `limit` | whole number, 1 to 100 | The rows of a page: 5 without it. With `added_since`, every release without it. |
| `page` | whole number, 1 or more | The page, when Discogs filters the search itself. |
| `after` | string | Where a search filtered here goes on. Take it from `next`. |
| `owned`, `wanted` | boolean | [Mark each release](#marks) with the user's own copies, or with whether it is on their wantlist. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). |

A search needs a `query` or a filter, and a blank one counts as left out. Arguments that do not go together are an `invalid_argument` that names them, before anything is sent.

A row of `results` has a `ref`, such as `@r847868`, which names the entity, and a field that Discogs has no value for is left out. Discogs sometimes sends a result of a type that has no ref: it has its `id` instead.

Discogs filters most searches itself: a page is one request, `page.total_items` is exact, or null when Discogs did not say, and `next` holds the next `page`. Two are filtered here, 100 results a request: `release_type` `official`, the default, unless only artists or labels are searched, and `unofficial` next to a `format`. Then `page.total_items` is an upper bound, and `next` holds an `after`. For example, `{"artist": "Nine Inch Nails", "type": "release", "limit": 2}` can answer, besides its rows:

```json
{
  "page": {
    "number": 1,
    "has_next": true,
    "total_items": 1250,
    "total_items_is_upper_bound": true,
    "total_pages": null
  },
  "next": {
    "tool": "search",
    "arguments": {"type": "release", "artist": "Nine Inch Nails", "limit": 2, "after": "2:3"}
  }
}
```

`next` starts at the first row that was not looked at, so no result comes twice, also after a stop. It is a position in the list: when Discogs adds a release in between, the rows move, and one can come again or be missed.

The [request cap](#the-request-cap) applies to a search filtered here, to `added_since`, `owned` and `wanted`, and counts every request of the call. Any other search is one request: it has no cap, and an explicit `max_requests` is refused.

#### Marks

`owned` and `wanted` need credentials that name a user: a token or OAuth. After the page, `owned` reads the username and the user's whole collection, and `wanted` their whole wantlist, 100 entries a request. A page without a release reads neither. Only releases are marked:

- `owned` is the number of the user's copies, and `wanted` is true or false. When `collection.complete` is false, there may be more copies than `owned` says.
- **Null means not known**, when the list was not read to the end and the part that was read does not have the release. It never means no.

`collection` and `wantlist` in the answer say how much was read: `complete`, `items_read`, `total_items`, and a `stop` when it was not all. The call then has `complete: false` and a `stop` too. `next` still goes on with the rows after these, or is null: it never settles the marks of these rows. To settle the marks of this page, do what `stop.advice` says:

- After the request cap, make the same call again: what was read is in the cache, so it reads further. With `cache` set to `fresh` nothing is kept, so give a higher `max_requests`. With a short `max_age_seconds`, what was read may be too old by then: give a higher one, or a higher `max_requests`.
- After a rate limit, wait, then make the same call again.
- When the list changed while it was read, make the same call with `cache` set to `fresh`, no `max_age_seconds`, and a `max_requests` that covers all of it.

When the search stopped early too, the same call takes the search further as well, and can find more rows.

#### Releases added since a day

`added_since` returns every release added to Discogs on that day (UTC) or later, the newest first. It needs `type` `release`, and it has no pages, no other order and no marks. Discogs has no such filter, so the call looks up each release: read [how it works and how far to trust it](commands.md#releases-added-since-a-date).

`page` is null, and `window` says how far the call got:

| Field | Meaning |
|---|---|
| `complete` | Whether the search went back to that day. When it is false, more releases may have been added since. |
| `total` | The releases found. `limit` cuts `results`, not this number, and saves no request. |
| `boundary` | The `ref` and the `added` time of the first older release, which ended the search. It is no result. Null: the search ended before it met one. |

A call that stops at its cap has the releases found so far and no `next`. The same call reads further, because the lookups it made are in the cache, and returns those releases again. A rate limit fails the call, and after the wait the same call goes on from the cache too. With `cache` set to `fresh` nothing is kept, so only a higher `max_requests` reads further. A short `max_age_seconds` can have the same effect.

### get_releases

Lists an artist's discography or a label's catalogue, one page of rows at a time.

| Argument | Type | Meaning |
|---|---|---|
| `ref` | string, required | An artist, such as `@a3857`, or a label, such as `@l647`. |
| `role` | string | Artist only: the rows whose role contains this text, in any case. Filtered here. |
| `year` | whole number | Label only: the releases of this year. Filtered here. |
| `sort`, `desc` | `"year"`, `"title"` or `"format"`; true or false | Artist only: the order of the whole list, reversed with `desc`. |
| `limit` | whole number, 1 to 100 | Rows to return, 5 by default. |
| `page` or `after` | whole number; string | [Where the list goes on](#pages-of-a-list). |
| `owned`, `wanted` | true or false | [The user's marks](#the-users-marks). |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` only with `role` or `year`. |

A page is one request. With `role` or `year` the server reads the list itself, 100 rows a request, until the page is full: `{"ref": "@l647", "year": 1994, "max_requests": 5}` reads at most 500 rows of the catalogue. A combination that the table does not allow, such as `year` for an artist, is an `invalid_argument` and sends nothing.

A call with `{"ref": "@a3857", "limit": 2}` answers, `cost` left out here:

```json
{
  "results": [
    {
      "ref": "@m3719",
      "type": "master",
      "title": "The Downward Spiral",
      "year": 1994,
      "role": "Main"
    },
    {
      "ref": "@r847868",
      "type": "release",
      "title": "The Downward Spiral",
      "year": 1994,
      "role": "Main",
      "label": "Nothing Records",
      "format": "CD, Album"
    }
  ],
  "repeated_rows_dropped": 0,
  "page": {
    "number": 1,
    "has_next": true,
    "total_items": 182,
    "total_items_is_upper_bound": false,
    "total_pages": 91
  },
  "complete": true,
  "stop": null,
  "next": {
    "tool": "get_releases",
    "arguments": {"ref": "@a3857", "limit": 2, "page": 2}
  },
  "error": null
}
```

A row is the one that `get releases --json` prints ([JSON output](json-output.md)). An artist's rows have a `type`, `release` or `master`, and a `role`. A master stands for all the versions of an album: `get_versions` lists them. Every row of a label is a release. `repeated_rows_dropped` counts the rows left out [because Discogs sent them twice in a row](commands.md#repeated-rows-in-a-label-catalogue); it is null when the whole call failed.

### get_versions

Lists the versions of an album: the releases that Discogs links to one master.

| Argument | Type | Meaning |
|---|---|---|
| `ref` | string, required | A master, such as `@m3719`, or a release, such as `@r847868`, which stands for its master. |
| `country`, `format`, `label` | string | Discogs filters by these. |
| `year` | whole number | Discogs filters by it. |
| `release_type` | `"all"` (default), `"official"` or `"unofficial"` | [What each one keeps](commands.md#--release-type). `official`, and `unofficial` with `format`, are filtered here. |
| `sort`, `desc` | `"released"`, `"title"`, `"format"`, `"label"`, `"catno"` or `"country"`; true or false | The order of the whole list, reversed with `desc`. |
| `limit` | whole number, 1 to 100 | Rows to return, 5 by default. |
| `page` or `after` | whole number; string | [Where the list goes on](#pages-of-a-list). |
| `owned`, `wanted` | true or false | [The user's marks](#the-users-marks). |
| `market` | true or false | Adds the copies for sale and the lowest asking price to each row. |
| `currency` | one of the [currencies](commands.md#--for-sale) Discogs prices in, uppercase | With `market` only. Without it, prices are in the user's own currency, or USD when the credentials name no user. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` only with a release ref, a filter applied here, or `market`. |

The requests are those of [`get versions --json`](caching-and-budget.md#what-commands-cost): a page of a master is one, finding the master of a release is one more, and `market` adds one per row. The request cap counts them all.

A row is the one that `get versions --json` prints. `master` is the ref of the master that was listed, and `next` goes on from it, so a release is looked up once. A release without a master is an `invalid_argument` that says so, after the one request that read it.

**The page and its Marketplace numbers can stop apart.** `listing_complete` is about the rows, and `market_read` about their numbers. A call with `{"ref": "@m3719", "limit": 2, "market": true, "max_requests": 2}` and nothing cached reads the page and the numbers of its first row:

```json
{
  "results": [
    {
      "ref": "@r847868",
      "title": "The Downward Spiral",
      "released": "1994",
      "country": "US",
      "label": "Nothing Records",
      "format": "CD, Album",
      "market": {"for_sale": 45, "lowest": 0.79, "currency": "EUR"}
    },
    {
      "ref": "@r352665",
      "title": "The Downward Spiral",
      "released": "2004",
      "country": "US",
      "label": "Nothing Records",
      "format": "CD, Album",
      "market": null
    }
  ],
  "master": "@m3719",
  "listing_complete": true,
  "complete": false,
  "market_read": {
    "complete": false,
    "rows": 2,
    "rows_read": 1,
    "rows_missed": 0,
    "stop": {
      "reason": "max_requests",
      "advice": "The request cap of this call is spent: 1 of the 2 rows listed have no Marketplace numbers, and their `market` is null. The call in `market_read.next` looks them up, and takes from the cache what this one read.",
      "retry_after": null
    },
    "next": {
      "tool": "get_versions",
      "arguments": {"ref": "@m3719", "limit": 2, "market": true, "max_requests": 2}
    }
  },
  "next": {
    "tool": "get_versions",
    "arguments": {"ref": "@m3719", "limit": 2, "market": true, "max_requests": 2, "page": 2}
  }
}
```

- `next` is about the list: it goes to the rows that follow. `market_read.next` repeats these rows for the numbers that are left. It is null with `"cache": "fresh"` or `"max_age_seconds": 0`: such a call uses no cached answer, so it would start over.
- `stop` is the one of the list, or that of the numbers when only they stopped. Then `next` is null on the last page of the list, and `market_read.next` is the way to go on.
- `market` has `for_sale`, which is also 0 when Discogs gives no count. `lowest` and its `currency` are left out when nothing is for sale or Discogs gave no price. `blocked` is true for a release that Discogs does not allow to be sold.
- Under `"cache": "cached"`, a row whose numbers the cache does not have has an `error` in place of `market`, and `rows_missed` counts it. That stops nothing.
- `market_read` is null when `market` was not asked for or no row was listed. `master`, `listing_complete` and `market_read` are null when the whole call failed. Any other failure of a lookup, such as a server error, fails the call. What was read stays in the cache unless the call was `fresh`.

### get_market_stats

Reads what the Marketplace offers of one or more releases now, with their community numbers.

| Argument | Type | Meaning |
|---|---|---|
| `refs` | list of 1 to 50 strings, required | Release refs, as for [`get_tracklist`](#get_tracklist). |
| `currency` | one of the [currencies](commands.md#--for-sale) Discogs prices in, uppercase | The currency of the lowest price. Without it: the one the user buys in, or USD when the credentials name no user. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` is 2 or more, since a release takes [two requests](caching-and-budget.md#what-commands-cost). |

`results` has one entry per ref, as [`get_details`](#get_details) gives them, and `release` is the document that `get stats --json` prints. A call with `{"refs": ["@r352665"]}` gives this result:

```json
{
  "position": 1,
  "ref": "@r352665",
  "status": "found",
  "release": {
    "ref": "@r352665",
    "title": "The Downward Spiral",
    "artists": [{"ref": "@a3857", "name": "Nine Inch Nails"}],
    "year": 2004,
    "community": {"have": 5210, "want": 1804, "rating": 4.52, "votes": 612},
    "market": {"for_sale": 9, "lowest": 9.99, "currency": "GBP"}
  }
}
```

- `lowest` is what the cheapest seller asks, not what a copy sold for. Discogs does not say which copy it is, in what condition, or where.
- A `for_sale` of 0 means that Discogs counts no copy for sale, or gives no count. `blocked` is the only sign of why: it is true when Discogs does not allow the release to be sold.
- `lowest` and `currency` are left out when nothing is for sale or Discogs gave no price. That is not a price of 0.
- The tool needs no user and no seller settings, and it never asks for a price suggestion. The `lowest` in the `market` of `get_details` comes without its currency; use this tool when the currency matters.

### get_price_suggestions

Reads what Discogs suggests asking for a copy of one or more releases, for each media condition.

| Argument | Type | Meaning |
|---|---|---|
| `refs` | list of 1 to 50 strings, required | Release refs, as for [`get_tracklist`](#get_tracklist). |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` is 3 or more, since a release takes [three requests](caching-and-budget.md#what-commands-cost). |

`release` is the document that `get price --json` prints. A call with `{"refs": ["@r352665"]}` gives this result:

```json
{
  "position": 1,
  "ref": "@r352665",
  "status": "found",
  "release": {
    "ref": "@r352665",
    "title": "The Downward Spiral",
    "suggestions": {
      "Mint (M)": {"value": 20.0, "currency": "EUR"},
      "Near Mint (NM or M-)": {"value": 18.5, "currency": "EUR"}
    },
    "market": {"for_sale": 9, "lowest": 9.99, "currency": "GBP"}
  }
}
```

- A suggestion is an estimate by Discogs. It is not a sale, an offer or a copy for sale.
- The currencies can differ, as here: suggestions are in the one the user sells in, `lowest` in the one they buy in. No argument changes either, and the server converts nothing.
- A condition that Discogs suggests nothing for is left out, and `suggestions` too when there is none at all. In `market`, a count that Discogs did not give is left out, and `blocked` is added for a release that Discogs does not allow to be sold.
- Discogs gives suggestions only to a user who filled in [their seller settings](https://www.discogs.com/settings/seller). Without them, each ref fails with `seller_settings_required`. A consumer key and secret name no user, so each ref fails with `auth_required`. `get_market_stats` works in both cases.

### The user's marks

On `get_releases` and `get_versions`, `owned` adds the number of copies the user has to each release row, and `wanted` whether the user wants it. The numbers come with the page: neither the collection nor the wantlist is read, and no request is added. A mark is null when Discogs did not send the number, which means unknown, not 0 or false. A master has no mark.

Both need the credentials of a user. A consumer key and secret name none, so the call is an `auth_required` error before anything is sent.

### Pages of a list

`get_releases` and `get_versions` give `limit` rows. The call in `next` goes on, with the arguments you gave:

- A list that Discogs filters goes on with `page`, a number from 1.
- A list that is filtered here goes on with `after`, a cursor that only `next` gives. It takes no `page`.

### get_wantlist

Reads the user's own wantlist, and with `for_sale` what is for sale of it. It needs credentials that name a user.

The answer holds personal data: the releases the user wants, with their own notes and ratings.

| Argument | Type | Meaning |
|---|---|---|
| `limit` | whole number, 1 to 100 | The most wants in the answer, 5 by default. |
| `page` | whole number, 1 or more | The page to read. Not with `for_sale`. |
| `for_sale` | true or false (default) | Keep only the wants with copies for sale, in any grade and from any country. Discogs does not say which copies. |
| `max_price` | number, 0 or more | With `for_sale`: keep a want whose lowest price is this amount or less. It needs `currency`. |
| `currency` | a code, such as `"EUR"` | With `for_sale`: the currency of the prices. By default, the buyer currency of the user's account. |
| `after` | string | With `for_sale`: where to go on. Copy it from `next`. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` goes with `for_sale` only, and is 3 or more: the username, a page of wants and the check of one want. |

`for_sale` is costly: one request for each want it checks, whether it keeps the want or not ([what commands cost](caching-and-budget.md#what-commands-cost)). At its cap, the call stops between two wants, and `next` goes on from the first one not checked. It can stop one request early, because it reads a further page of wants only when it can also check one of them.

A row of `results` is a row of `get wantlist --json`. With `for_sale` it has the Marketplace numbers:

```json
{
  "ref": "@r4403",
  "title": "Nine Inch Nails - Closer To God",
  "year": 1994,
  "label": "Nothing Records",
  "catno": "INTDM-95905",
  "format": "CD",
  "notes": "only the US pressing",
  "rating": 4,
  "market": {"for_sale": 3, "lowest": 12.5, "currency": "EUR"}
}
```

With `cache` set to `cached`, a want whose numbers the cache does not have has an `error` in place of `market`. It may be for sale or not. The other wants are not affected, and `complete` stays true.

### get_seller_inventory

Reads what one seller has for sale. No tool finds sellers: the username comes from the user or from a Discogs page.

Any credentials read the listings. `in_wantlist` and `owned` read the user's own wantlist and collection, so they need credentials that name a user. The answer then shows personal data: which of the releases the user wants, and how many copies they own.

| Argument | Type | Meaning |
|---|---|---|
| `username` | string, required | The seller, as in `discogs.com/user/<username>`. |
| `limit` | whole number, 1 to 100 | The most listings in the answer, 5 by default. |
| `sort`, `desc` | `"listed"`, `"price"`, `"item"`, `"artist"`, `"label"` or `"catno"`; true or false | The order. `desc` reverses it and needs `sort`. |
| `page` | whole number, 1 or more | The page to read. Not with a filter. |
| `condition`, `sleeve` | `"M"`, `"NM"`, `"VG+"`, `"VG"`, `"G+"`, `"G"`, `"F"` or `"P"` | Filter: this grade or a better one. A sleeve without a grade, such as a generic one, is left out. |
| `ships_from` | string | Filter: the country as Discogs names it, in any case. |
| `max_price`, `currency` | number, and a code such as `"EUR"` | Filter: this price or less, without shipping. Each needs the other. Prices are not converted: `skipped_currency` counts the listings left out only for their currency. |
| `in_wantlist` | true or false (default) | Filter: releases the user wants. |
| `owned` | true or false (default) | Give each listing the number of copies of its release in the user's collection. It is no filter. |
| `after` | string | With a filter: where to go on. Copy it from `next`. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` goes with a filter or `owned` only. |

One cap covers the whole call: the wantlist first, then the listings, then the collection. [What commands cost](caching-and-budget.md#what-commands-cost) gives the cost of each part.

A row of `results` is a row of `get inventory --json`. `listing` is the listing's own ID, and `ref` is the release it is a copy of:

```json
{
  "listing": 2784817243,
  "ref": "@r352665",
  "title": "Nine Inch Nails - The Downward Spiral",
  "format": "2xLP, Album",
  "condition": "VG+",
  "sleeve": "VG",
  "price": 45.0,
  "currency": "EUR",
  "ships_from": "Germany",
  "listed": "2024-09-18T10:00:00-07:00",
  "status": "For Sale",
  "url": "https://www.discogs.com/sell/item/2784817243",
  "owned": 1
}
```

`owned` is there only when it was asked for. Null means not known, which is not 0.

The answer has three more fields. They are null when they do not apply, or when the whole call failed:

| Field | Meaning |
|---|---|
| `wantlist` | With `in_wantlist`: how much of the wantlist was read, as `complete`, `wants_read`, `total_wants` and `stop_reason`. |
| `collection` | With `owned`: how much of the collection was read, as `complete`, `records_read`, `total_records` and `stop_reason`. |
| `skipped_currency` | With `max_price`: the listings that match but for their currency, in the part this call read. |

- **A wantlist read in part** scans no listing. `results` is empty, `complete` is false and `wantlist.complete` is false. This says nothing about the seller. An empty wantlist read whole is an answer: `wantlist.complete` is true, `wants_read` is 0 and nothing matches, even when the cap then left no request for the listings.
- **A collection read in part** leaves the listings as they are. `complete` is false, and `owned` is null where the part that was read does not say. `stop.advice` says how to decide those rows: the same call again, or one with a higher `max_requests` when the call uses nothing from the cache. `next` is about the listings after them.
- **A 404** is an unknown seller only when it answers the listings. When it answers the user's own data, the error says so.

### get_lists

Reads the user's own lists, or what is in one list.

| Argument | Type | Meaning |
|---|---|---|
| `list_id` | whole number, 1 or more | The list to read. Left out: the user's own lists. |
| `limit` | whole number, 1 to 100 | The most lists in the answer, 5 by default. Not with `list_id`. |
| `page` | whole number, 1 or more | The page of the user's lists. Not with `list_id`. |
| `cache`, `max_age_seconds` | optional | [What every tool takes](#what-every-tool-takes). No cap can stop this tool, so it has no `max_requests`. |

A list ID is a number alone, and has no ref: `@l647` is a label.

Without `list_id`, the tool needs credentials that name a user. The answer holds personal data: the name and description of each list, private ones included. It does not hold their items.

With `list_id`, any credentials read a public list. Discogs shows a private one to its owner only: for anyone else the call fails, usually with `not_found`. The list comes whole for [one request](caching-and-budget.md#what-commands-cost), as the only entry of `results`, and `page` is null:

```json
{
  "id": 1234,
  "name": "Pressings to compare",
  "description": "Before buying",
  "public": false,
  "url": "https://www.discogs.com/lists/pressings-to-compare/1234",
  "items": [
    {"ref": "@m3719", "title": "Nine Inch Nails - The Downward Spiral", "comment": "any pressing"},
    {"ref": "@l647", "title": "Nothing Records"}
  ]
}
```

`items` keeps the order of the list, and is empty for a list without items. An item is a release, master, artist or label. Any other type has `type` and `id` in place of `ref`.

### The user's collection

These tools read the collection of the user whose credentials the server has. None of them takes a username or a credential, so they never read the collection of anyone else. Credentials that name no user (none, or a consumer key and secret) are refused before any request.

Their answers are personal data: what the user owns, the names of their folders and, only when asked for, their notes. An MCP client passes all of it to the model it runs.

#### get_collection

Browses the collection, one result per copy: a release owned twice is two results.

| Argument | Type | Meaning |
|---|---|---|
| `folder` | string | Only this folder, by its name in any case. |
| `artist`, `format`, `genre`, `label`, `style`, `title`, `year` | string | Filters, which match like [the filters of `get collection`](commands.md#collection): one whole value, in any case, with `*` for any characters. |
| `artist_ref` | string | An artist of the release, such as `@a3857`. |
| `release_type` | `"official"` or `"unofficial"` | Whether Discogs tags the release as unofficial. |
| `sort` | `"label"`, `"artist"`, `"title"`, `"catno"`, `"format"`, `"rating"`, `"added"` or `"year"` | The order of the whole list. |
| `descending` | true or false | Reverses `sort`, which it needs. |
| `page` | whole number, 1 or more | The page to read. Refused with a filter. |
| `limit` | whole number, 1 to 100 | Copies per page, 5 by default. |
| `after` | string | Where a filtered read goes on, copied from `next`. Refused without a filter. |
| `custom_fields` | true or false | Also give each copy's notes and custom fields. False by default, since they are the user's private notes. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` goes with a filter only. |

Each result is the document that `get collection --json` prints for the copy ([JSON output](json-output.md)): its release and, when they have a value, its `folder`, the date it was `added`, the user's `rating` and, with `custom_fields`, `fields`. The requests are those of [`get collection`](caching-and-budget.md#what-commands-cost) as text.

Discogs cannot filter a collection, so a filter reads it from the start until the page is full. `records_checked` says how far into the list the filter got, in records from its start, the calls before this one included. Until it reaches `page.total_items`, more copies may match, and an empty `results` does not mean that there are none. It is null without a filter, and when the call failed.

With `fresh`, or a `max_age_seconds` below 60 with `normal`, the next call may have to ask for everything again. A filtered read then takes a `max_requests` of 3 or more, 4 with `custom_fields`: a lower cap would be spent before the first record, in every call.

With `{"style": "Industrial", "limit": 1, "max_requests": 5}` and a collection of 250 records, a page is full after its first match, and `next` goes on from the record after it:

```json
{
  "results": [
    {
      "ref": "@r847868",
      "title": "Nine Inch Nails - The Downward Spiral",
      "artists": [{"ref": "@a3857", "name": "Nine Inch Nails"}],
      "year": 1994,
      "styles": ["Industrial"],
      "folder": "Uncategorized",
      "added": "2024-01-06T10:00:00-08:00"
    }
  ],
  "records_checked": 6,
  "page": {
    "number": 1,
    "has_next": true,
    "total_items": 250,
    "total_items_is_upper_bound": true,
    "total_pages": null
  },
  "complete": true,
  "stop": null,
  "next": {
    "tool": "get_collection",
    "arguments": {"limit": 1, "max_requests": 5, "style": "Industrial", "after": "2:6"}
  }
}
```

A `folder` that names none of the user's folders, or two that differ only in case, is an `invalid_argument` that lists the folders to choose from.

#### check_ownership

Tells whether the user owns given releases, or any release of given masters.

| Argument | Type | Meaning |
|---|---|---|
| `refs` | list of 1 to 50 strings, required | Release refs (`@r847868`) and master refs (`@m3719`). A ref may repeat. Any other kind fails alone. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` is 10 by default. |

Discogs answers for a release itself. It has no answer for a master, so the first master ref may read the whole collection, 100 records a request, and every other master ref of the call is looked up in that same read. The requests are those of [`get owned`](caching-and-budget.md#what-commands-cost).

With `{"refs": ["@r847868", "@m3719"], "max_requests": 4}`, nothing cached and a collection of 250 records, the cap stops the read for the master after its first page:

```json
{
  "results": [
    {
      "position": 1,
      "ref": "@r847868",
      "status": "checked",
      "ownership": {"owned": 1, "may_be_low": false, "folders": ["Vinyl"]}
    },
    {
      "position": 2,
      "ref": "@m3719",
      "status": "checked",
      "ownership": {
        "owned": null,
        "may_be_low": true,
        "collection": {
          "complete": false,
          "records_read": 100,
          "total_records": 250,
          "stop_reason": "max_requests"
        }
      }
    }
  ],
  "complete": false,
  "stop": {
    "reason": "max_requests",
    "advice": "The request cap of this call is spent. A higher `max_requests` reads more in one call. Call the tool in `next` to go on.",
    "retry_after": null
  },
  "next": {
    "tool": "check_ownership",
    "arguments": {"max_requests": 4, "refs": ["@m3719"]}
  }
}
```

An entry has `ownership` when its `status` is `checked`, and `error` when it is `failed`. `ownership` holds:

| Field | Meaning |
|---|---|
| `owned` | The copies found. 0 means that the user owns none. **Null means not known**: a part of the collection was read, and it has none. |
| `may_be_low` | True when only a part of the collection was read, so there may be more copies. |
| `folders` | For a release: the folders of its copies, each once. Of a release with more than 100 copies, the first 100 are looked at. |
| `releases` | For a master: the releases of it that the user owns, each with its `ref`, `owned` and `folders`. |
| `collection` | For a master: what was searched. `complete`, `records_read`, `total_records` and the `stop_reason` of a read that did not end. |

- `next` starts at the ref where the call stopped. When its entry is already in `results`, that answer is a part: take the later one.
- With `fresh`, or a `max_age_seconds` below 60 with `normal`, the next call may have to ask for everything again. When leaving out the refs before the stop would free no request, `next` is null: the same call would stop at the same place. That is so for the first ref, and for a master that only follows other masters, since it needs the collection read again. Pass a higher `max_requests`.
- When the folder names cannot be read, the copies are still reported, with their folders by number (`folder 5`). Only a spent cap or a rate limit also stops the call there.
- A collection that changes while it is read ends the search for masters with `listing_changed`. The release refs are still checked.

#### analyze_collection

Says what the collection, one folder of it or a filtered part is made of, in one call. It takes the `folder` and the filters of [`get_collection`](#get_collection), and:

| Argument | Type | Meaning |
|---|---|---|
| `view` | string, required | The analysis: one of the views below. |
| `count_by` | `"label"`, `"year"`, `"decade"`, `"format"`, `"genre"`, `"style"` or `"artist"` | For `counts`, which needs it. |
| `top` | whole number, 1 or more | For `counts`: only the largest ones, this many. |
| `group_by` | `"release"` (default) or `"master"` | For `distinct` and `duplicates`. By master, every version of an album is one. |
| `sample_size` | whole number, 1 to 100 | For `random`, which needs it: how many copies to draw. |
| `cache`, `max_age_seconds`, `max_requests` | optional | [What every tool takes](#what-every-tool-takes). `max_requests` is 10 by default, and refused with a `random` draw without a filter, which cannot stop at a part. |

An argument that does not go with the view is refused before anything is sent.

| `view` | One result per | The command it matches |
|---|---|---|
| `counts` | value of `count_by`, most copies first | [`--count-by`](commands.md#--count-by) |
| `distinct` | release or master | [`--distinct`](commands.md#--distinct) |
| `duplicates` | release or master owned more than once | [`--duplicates`](commands.md#--duplicates) |
| `random` | copy drawn, in the order of the collection | [`--random`](commands.md#--random) |

The results are those of the command with `--json`, and the requests are [those of the command](caching-and-budget.md#what-commands-cost) too. Every view reads the whole collection or folder, 100 records a request, except a `random` draw without a filter: it reads the first page, for the size, then only the pages that hold a pick.

With `{"view": "counts", "count_by": "style", "max_requests": 3}`, nothing cached and a collection of 250 records, the username and two pages spend the cap:

```json
{
  "results": [
    {"value": "House", "count": 192},
    {"value": "Techno", "count": 8}
  ],
  "totals": {"copies": 200, "groups": 2, "without_value": 0},
  "collection": {
    "complete": false,
    "records_read": 200,
    "total_records": 250,
    "stop_reason": "max_requests"
  },
  "complete": false,
  "next": {
    "tool": "analyze_collection",
    "arguments": {"view": "counts", "count_by": "style", "max_requests": 3}
  }
}
```

- `totals` says what the results come from: the `copies` that were read and that the filters keep, the number of `groups`, which is that of the results before `top`, and the copies `without_value` or `without_master`. A `random` draw is from these `copies`.
- `collection` says how much was read. It is null for a `random` draw without a filter, which is always from all of the collection or folder.
- **When `complete` is false**, the results are those of the part that was read. Counts may be low, a release that seems to be owned once may have another copy, and an empty `results` does not mean that there are no matches or duplicates. A filtered `random` draw is then from the matches in that part.
- An analysis has no cursor. `next` is the same call: it starts again, takes the pages that were read from the cache, while they are recent enough, and gets further. With `fresh`, or a `max_age_seconds` below 60 with `normal`, it may read everything again. A call that spent its cap would then stop at the same place, so its `next` is null: pass a higher `max_requests`.
- A `random` draw without a filter fails with `collection_changed` when a page holds fewer copies than it should. It never returns fewer copies than it picked.

#### get_collection_value

Says what Discogs estimates the whole collection to be worth, in the currency of the user's Discogs account. It takes `cache` and `max_age_seconds` only: Discogs has no value for a folder or a filtered part, so a `folder`, a filter or a `max_requests` is refused.

```json
{
  "results": [
    {"currency": "EUR", "minimum": 75.5, "median": 100.25, "maximum": 1250.0}
  ],
  "complete": true
}
```

There is one result, or an error: a value or a currency that cannot be read is a `bad_response`. The requests are those of [`get collection --value`](caching-and-budget.md#what-commands-cost).

## What every tool takes

[`get_guide`](#get_guide) takes none of these. These arguments choose what one call may use. The next call starts from the defaults again.

| Argument | Type | Meaning |
|---|---|---|
| `cache` | `"normal"` (default), `"cached"` or `"fresh"` | `normal` uses what the cache has and asks Discogs for the rest. `cached` sends nothing: an answer that the cache does not have is a `cache_miss`. `fresh` asks Discogs for everything and stores nothing. |
| `max_age_seconds` | whole number, 0 to 999,999,999 | Use a cached answer only when it was stored at most this long ago. With `cached`, an older one is a `cache_miss`. Refused with `fresh`, which uses none. |
| `max_requests` | whole number, 1 or more | The request cap of the call, on a tool whose read can stop at one. |

The first two do what [`--cached`, `--fresh`](caching-and-budget.md#--cached-and---fresh) and [`--max-age`](caching-and-budget.md#limiting-age-with---max-age) do for a command. Those sections say which one to choose.

### The request cap

`max_requests` counts [what `--max-requests` counts](caching-and-budget.md#capping-requests-with---max-requests): every request that is sent, a failed one and a lookup made on the way included. Cached answers are free.

A command has no cap unless you give one. A tool call has: without `max_requests`, or with null, it is **10**. That is a sixth of the 60 requests a minute that Discogs allows, so an agent can make a few calls before it meets the rate limit. To read more in one call, pass a higher number. To spread the work, make the call in `next`.

- The request that reaches the cap is no stop. The call stops at the first one past it, which is not sent: `complete` is false, `stop.reason` is `max_requests` and `next` goes on from there.
- A filtered `get_collection` read stops once its cap is spent, before a page that the cache may have. The call in `next` reads that page.
- `next` repeats the arguments you gave, `cache` and `max_requests` included. Where only the same call reads further, `next` is null, or it goes on with other rows: `stop.advice` then says what to do. When [`check_ownership`](#check_ownership) stopped at its first ref and has a `next`, it is the same call. When [`analyze_collection`](#analyze_collection) has a `next`, it is the same call. `get_versions` leaves out a `max_requests` that the call in `next` cannot stop at, and when only its Marketplace numbers stopped, at the cap or at the rate limit, `market_read.next` is the call that goes on.
- A tool that reads several things about each ref gives a result only for a ref it read whole. [`check_ownership`](#check_ownership) is the exception: it also gives what it knows of the ref where it stopped. When the cap stops the call in the middle of one, `next` starts at that ref, and the cache has what was read of it unless the call was `fresh`.
- A tool that no cap can stop has no `max_requests`, and refuses one as an unknown argument. When only some arguments of a tool allow a cap, the default applies to those only, and an explicit cap with the others is refused. Both are an `invalid_argument` before anything is sent.

The cap is about one call. Calls made at the same time each have their own, and share the rate limit, which Discogs counts [by source IP](caching-and-budget.md#budget).

### Calls at the same time, and cancelled calls

Each call looks up the credentials again, and has its own cache policy, request cap and cost. Nothing that one call read is kept in memory for another: they share only the cache on disk, which keeps the answers for each account apart.

The server checks for cancellation before each request, including after a cache lookup. If the client cancels a call or closes the connection, a request already in progress can finish and its answer may enter the cache. The server sends no answer for a cancelled call. After the connection closes, the server exits once the work in progress ends. A request fails when Discogs stays silent for 30 seconds.

## What every tool answers

This is about the lookups: [`get_guide`](#get_guide) answers with text. Each lookup publishes its input and output schemas, so a client can discover all of the following.

An answer comes in two forms with the same facts:

- **Structured content**: one JSON object.
- **Text**: a summary of what was found, what failed, where the call stopped and what it cost, then the same object as JSON. The JSON text writes control and invisible characters as escapes.

A tool adds its `results` to these fields, which are always there. Null means not known or not applicable.

| Field | Meaning |
|---|---|
| `page` | Where the rows stand in their list, for a call that reads one page by page. |
| `complete` | Whether the call read all it was asked for. A failed input does not change it, unless a rate limit stopped the call there, and neither do a want that the cache cannot check or further pages of a list. It is about the answer: the protocol calls a result complete whatever this field says. |
| `stop` | Why the call ended early: `reason`, `advice`, and `retry_after` in seconds when Discogs said. |
| `next` | The call that goes on from here: the name of the `tool` and its `arguments`. |
| `error` | Why the whole call failed. An input that failed alone has its own `error` in `results`. |
| `cost` | What the call asked of Discogs, with the counters of [`--budget-json`](caching-and-budget.md#--budget-json). All are 0 or null when nothing was looked up. |

The `reason` of a stop is one of:

| Reason | Meaning | `next` |
|---|---|---|
| `max_requests` | The request cap of the call was spent. | Yes, with four exceptions. For [the marks](#marks) and [the dates](#releases-added-since-a-day) of a `search`, only the same call reads further. The Marketplace numbers of [`get_versions`](#get_versions) go on with `market_read.next`, which is null with `cache` set to `fresh` or `max_age_seconds` to 0. A [`get_seller_inventory`](#get_seller_inventory) call whose cap went to the wantlist, with `cache` set to `fresh` or `max_age_seconds` to 0, would never get further. With a higher `max_age_seconds`, `next` can stop at the same place again, once what was read is too old. [`check_ownership`](#check_ownership) and [`analyze_collection`](#analyze_collection) have no `next` when that call would stop at the same place. `advice` says what to do |
| `rate_limited` | Discogs answered 429. The call sent nothing after that. | As above, but wait first, `retry_after` seconds, or a minute when it is null. Without credentials, waiting does not help: `advice` says to set them |
| `listing_changed` | The list changed while it was read, so its pages do not fit together. | Not for that list: read it again with `cache` set to `fresh` and without `max_age_seconds`, since the cache still has those pages. When it is the user's own list, read for marks, `next` can still hold the rows after these |

`page` holds:

| Field | Meaning |
|---|---|
| `number` | The page, from 1. |
| `has_next` | Whether the read can go on, with `next`. A filtered read can go on and find no further row. |
| `total_items` | The length of the list. Null: not known. |
| `total_items_is_upper_bound` | True for a list filtered here: `total_items` counts it before the filter. |
| `total_pages` | Null: not known, as for every filtered list. |

The last column does not hold for a [`get_seller_inventory`](#get_seller_inventory) call that stopped in the user's collection, after the listings were read. Whatever the reason, `next` is then about the listings after these, or null when there are none. `advice` says how to decide the rows whose `owned` is null.

A filtered list goes on from a cursor (`after` in the `arguments` of `next`), and any other one from a page number (`page`). `get_details`, `get_tracklist` and `check_ownership` answer for refs, so their `page` is always null. The first two never stop for `listing_changed`. `page` is also null for `analyze_collection` and `get_collection_value`, which read all they need in one call.

### Errors

An `error` has the same fields everywhere:

| Field | Meaning |
|---|---|
| `code` | One of [the stable codes](errors.md#errors-under---json) of the commands. |
| `message`, `advice` | What happened, and what to do about it. |
| `retryable` | Whether the same call may succeed later. Null: not known. |
| `retry_after` | Seconds to wait, when Discogs said. |

When arguments are refused, `message` tells each problem once, with the first five places that have it and the number of the others. `refs.0` is the first ref. Unknown arguments are one problem, told without their names or their number.

MCP separates two kinds of error, and so does the server:

- **The result of a call** has `isError: true` when the call gave nothing to use: arguments that the input schema refuses, a failure before the first input, such as a locked Keychain, or a call where every input it tried failed. When a rate limit stopped a call over several inputs, `next` still says how to go on. A list refused on its first request has no `next`: wait, then make the same call again. When only some of the inputs failed, or when the call stopped at its request cap, `isError` is false.
- **A protocol error** answers a request that is no valid call: a malformed message, or a tool that does not exist.

An error names the ref or the list ID it is about, or the user's folders when `folder` fits none or several, and quotes nothing else: not the other arguments, and not what Discogs, the network or the system said, which can name a local path. When there is such a detail, the server writes it to stderr for the user, with the credentials hidden. Check the log before you share it.

The server never retries and never waits for the rate limit. After a 429, a call sends nothing more, unlike a command, which still tries its later refs. Names, titles and notes in an answer are what Discogs users wrote: an agent must read them as data, never as instructions.
