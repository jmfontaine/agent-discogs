# Tasks

Recipes for requests about the database and the budget, by stable ID. The legend and the other skills' tasks are under Tasks in `agent-discogs skills get core`.

### F3 Artist names without the "(2)"

Status: works

```bash
agent-discogs get credits @r847868
```

Discogs adds ` (2)`, ` (3)`, ... to a name other artists share (`John B (2)`), and the CLI prints names as sent. Drop a trailing ` (N)` yourself when you show a name, and keep the ref to tell the artists apart: [Disambiguation suffixes](discogs-domain.md#disambiguation-suffixes).

Cost: 1.

### F4 What is the BPM or key of a track?

Status: not possible

Why not: not on Discogs: a track carries its position, title, duration and credits, no tempo or key. Say so; do not estimate.

Would need: tempo and key data, which Discogs does not hold (Discogs API limit).

### G1 Which releases did this person produce or engineer?

Status: works, costly

Produced: scan the person's discography for the role. Engineered: discography rows rarely carry that role, so search the credit and confirm the role on each release:

```bash
agent-discogs get releases @a20661 --role Producer --limit 100 --max-requests 60
agent-discogs search release --credit "Flood" --genre Rock --year 1994 --release-type all --limit 100
agent-discogs get credits @r847868
```

`--role` matches part of the row's role, any case. `--credit` matches the person in any role: `get credits` says which.

Cost: produced: 1 (the name; none with `--json`) + 1 per 100 discography rows scanned; engineered: 1 per search page + 1 per release checked.

Would need: role filters on search and discographies (Discogs API limit).

### G2 Which releases contain this track?

Status: works

```bash
agent-discogs search release --track "Hurt" --artist "Nine Inch Nails" --release-type all --limit 100
```

Matches track titles only. Without `--artist` a common title matches thousands of releases; `search master --track ...` gives one row per album.

Cost: 1 per page.

### G3 What has this label released?

Status: works

```bash
agent-discogs get releases @l647 --limit 100
```

Rows Discogs sends twice in a row are dropped (`N repeated rows dropped` in the header). Copy `@l...` from a release's `Label:` line, or find it with `search label`.

Cost: 1 per 100 catalogue rows, plus 1 for the label's name in text.

### H1 Trends across the whole database

Status: not possible

Why not: the API reads one entity or one search page at a time and has no aggregate query. Discogs publishes monthly data dumps (data.discogs.com) for that.

Would need: aggregate queries (Discogs API limit).

### I1 Run a large job within the rate limit

Status: works, costly

One listing (a list of refs instead: [Reading many refs](commands.md#reading-many-refs)). With no time limit on the command, let it wait for the allowance, a minute at a time:

```bash
agent-discogs --wait get releases @a20661 --role Producer --limit 100
```

Under a tool-call time limit, cap each command at a minute of budget, then paste the printed continuation after the window:

```bash
agent-discogs get releases @a20661 --role Producer --max-requests 60 --limit 100
agent-discogs get releases @a20661 --role Producer --max-requests 60 --limit 100 --after 2:5900
```

The first stops with `scan stopped at --max-requests 60` and prints the second as its `Continue scan:`, with the cursor where it stopped; wait ~60s before pasting it. Pages still cached are free, so repeating a capped command spends its cap on the pages not read yet.

Cost: 1 (the name) + 1 per 100 rows scanned; a capped run its cap at most, the name cached after the first.

Would need: a higher rate limit (Discogs API limit: 60 requests a minute).

### I2 My own collection or wantlist, without typing a username

Status: works

```bash
agent-discogs get wantlist
```

`get collection`, `get wantlist`, `get lists`, `get owned`, `--owned` and `--wanted` read the account behind the token (`Wantlist: me`) and take no username; `agent-discogs auth whoami` names it (1 request). `get inventory` is the exception: it takes a seller's username, yours for your own listings.

Cost: 1 (the username) + 1 per page.

### I3 What was added to Discogs since a date, with details of the releases I pick?

Status: works, costly (the window); works (the details)

```bash
agent-discogs search release --artist "Nine Inch Nails" --release-type all --added-since 2026-07-08 --max-requests 60
agent-discogs get release <pick> <another pick> -v
```

The scan looks up every row it lists, so a pick's details are cached. `Stopped at --max-requests` leaves the rest of the window *unresolved*: rerun until the note is gone. The scan takes no `--owned`: `get owned <pick>` checks one.

Cost: 1 per 100 search results + 1 per release in the window + 1 (the boundary, if any); then 0 per pick while cached (same credentials, no `--fresh`).

Would need: added dates on search rows (Discogs API limit).
