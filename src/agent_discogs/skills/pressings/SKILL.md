---
name: pressings
description: Telling Discogs releases apart. Load it when a task asks which pressing, version or edition a record is, which one is the original, how two pressings differ, or whether a release is a bootleg, counterfeit or pirate - versions and --release-type, identifiers (matrix, barcode), credits, catalog numbers.
allowed-tools: Bash(agent-discogs:*)
---

# agent-discogs: pressings

This skill assumes you have read `agent-discogs skills get core` (setup, refs, budget, errors). It names the commands for pressing research; `agent-discogs skills get core --ref commands` has their flags and output.

## Masters, releases, versions

A release is one product with its own label, catalog number, country, format and date. A master is a group of related releases, its versions, that contributors put together. It is no complete discography: an edition can be missing from it or have no master at all. Its tracklist is that of one version (`Main release:`), and the others can have more, fewer or other tracks. To list the versions, find the master (a release row's `→ @m...`, or `search master`) and run `get versions @m...`; to pin one pressing, or to find an edition outside the master, search releases with filters. [references/pressings-guide.md](references/pressings-guide.md) has the model and what usually shares a master.

## Telling releases apart

- **Versions** — `get versions @m...` lists one row per pressing, with Discogs' community counts (`have N · want N`); `--sort released` orders them by the date Discogs lists (a row with no year is undated), and `--country`, `--format`, `--label` and `--year` narrow it. Unlike `search`, its `--release-type` defaults to `all`, so unofficial versions are listed too: pass `--release-type official` to drop the tagged ones. `--owned` and `--wanted` mark each row with the user's own copies and wantlist at no extra request (`· owned ×2 · not wanted`; needs a token or OAuth): see `agent-discogs skills get collection` and `skills get marketplace`. `--market` ends each row with its Marketplace numbers (`· for sale: 6 from EUR 427.50`, `· for sale: 0`; `--currency CODE` for another currency), at 1 request per row: keep `--limit` small or pass `--max-requests` (details: `agent-discogs skills get marketplace`).
- **Catalog number and barcode** — `search release --catno ...` and `search release --barcode ...` give leads: several editions, from different plants, can share them.
- **Identifiers** — `get identifiers @r...` prints barcodes, matrix/runout etchings, label codes and rights societies. Compare the item with a whole variant, all sides. An identifier Discogs lacks is unknown, not different.
- **Several at once** — `get release @r... @r... -c` compares formats, labels, countries and dates without the tracklists; add `-v` for notes, credits, identifiers and companies.
- **Companies** — `get release @r... -v` ends with who made the record, one line per role (`Pressed By: Specialty Records Corporation [@l27576]`, `Glass Mastered At:`, `Manufactured By:`). The same barcode can come from two plants.
- **Which edition suits the user?** `agent-discogs skills get core --ref recommendations`.
- **Which edition is this copy?** [Matching a Copy to an Edition](references/pressings-guide.md#matching-a-copy-to-an-edition): what to compare, what rules a rival out, when to ask the collector.
- **Credits** — `get credits @r...` groups the people by role (Producer, Engineer, Mastered By, ...), with the tracks each worked on.
- **What makes a release unique**, and how formats, descriptions and identifiers are written on Discogs: [references/discogs-domain.md](references/discogs-domain.md).

## Unofficial releases

One tag, "Unofficial Release", covers bootlegs, counterfeits and pirate copies, so `--release-type unofficial` returns the three kinds together and no field tells them apart. `official` means no such tag, not verified authorization: an unofficial release nobody tagged is in it, and so is one tagged only "Partially Unofficial".

- **"All unofficial releases"**: that list is the answer, of the tagged ones.
- **"Bootlegs"**, here unreleased live or studio material (some collectors mean more: say which): that list only holds the candidates. No master, a stopped scan or a format description does not confirm one. Open [Unofficial Releases](references/discogs-domain.md#unofficial-releases-bootlegs-counterfeits-pirates), check each candidate and report confirmed, probable and unresolved ones apart, without the counterfeits and pirates.

## Common Patterns

| Goal | Commands |
|------|----------|
| Compare pressings | `search master "<title>"` → `get versions @m...` |
| Release → the other versions of its master | Copy `→ @m...` from any release row → `get versions @m...` |
| Which pressings do I own or want? | `get versions @m... --owned --wanted` (no extra request) |
| Which pressing is for sale, and cheapest? | `get versions @m... --format Vinyl --market --currency EUR --limit 20` (1 request per row on top of the page; no user needed); compare the `for sale:` tails. Discogs cannot sort versions by price |
| Do I own any pressing of it? | `get owned @m...`: only the releases you own, from one read of your collection (needs a token or OAuth; `agent-discogs skills get collection`) |
| Get original pressing | `search master "<title>"` → `get versions @m... --sort released --limit 100`, then compare the candidates as in A3: the first row is not the answer by itself |
| What year does the master show? | `get release @r... --master-year` or `get master @m...`: not proof of the first issue, F2 |
| Pick among look-alike rows | The rows cannot decide: compare the entries with the item, as in A7. `have N` and `want N` count the Discogs users who own or want a release, which says how scarce it may be, not which one is in hand |
| Look up a catalog number | `search release --catno "INT-92346"` → `get release @r...` of each row |
| Find by barcode or runout | `search release --barcode "606949235024"` (digits, no spaces); `search release --artist "Human League" --barcode "A3 TOWNHOUSE" --country UK --format LP --release-type all` (runout etching; try `TOWN HOUSE` too) → `get identifiers @r...` |
| Compare several pressings cheaply | `get release @r... @r... @r... -c` in one command; `tracks @r...` only when the tracklist matters |
| Identify the disc in hand (same catno, several pressings) | `get identifiers @r... @r...`, then A7 |
| Which of these are bootlegs? | `search release --artist "<name>" --release-type unofficial` lists the candidates; check each as [Unofficial releases](#unofficial-releases) says |

References: `agent-discogs skills get pressings --ref pressings-guide` (originals, matching a copy) and `--ref discogs-domain` (formats, unofficial releases).

## Tasks

Recipes for requests about pressings, by stable ID. The legend and the other skills' tasks are under Tasks in `agent-discogs skills get core`.

### A1 Which pressing is this barcode, and do I own or want it?

Status: works

Search the barcode with every release type (a counterfeit copies it), marking each row with your copies and your wantlist (needs a token or OAuth):

```bash
agent-discogs search release --barcode "606949235024" --release-type all --owned --wanted
```

Each row ends `· owned ×2 · not wanted` (`owned ?` or `wanted ?` when undecided) and names its album as `→ @m...`. Several rows: the barcode alone leaves the pressing *unresolved* (Reporting Results in `agent-discogs skills get core` defines the terms); an `owned` mark says which release the user filed, not which disc is in hand. With `@r847868` and another edition both listed, say "Your barcode is on two editions, @r847868 and ...; the matrix / runout on the disc may tell which is yours", not "You have @r847868". A2 compares runouts: one read off the disc that fits one edition makes it *confirmed* only when the copy contradicts every other. It is *probable* while another edition lists none and nothing else rules it out, or on a detail that favors one without ruling out the other, such as the country: ask for a mark both list. A runout the editions share, or that both lack, decides nothing. When the runout and the sleeve disagree, see A7.

For a big collection, cap the read, then ask about the editions it left open:

```bash
agent-discogs search release --barcode "606949235024" --release-type all --owned --max-requests 3
agent-discogs get owned @r847868 <other edition>
```

`<other edition>` is the ref of another row. A read the cap stopped exits 0 and says so (`the collection read stopped at --max-requests 3 (100 of 150 records read)`): an `owned` row is yours, though its count may be short, and an `owned ?` row is *unresolved*, never "not owned". `get owned` decides it for the refs you name, whatever the size of the collection. Running the capped search again also helps: it reads on past the cached pages.

Cost: 1 (the search) + 1 (the username) + 1 per 100 collection records + 1 per 100 wants; free while cached. Capped: 3 at most, then 1 per edition asked about + 1 (the folder list, when one is owned).

### A2 Which pressings carry this runout etching?

Status: works, costly

Search the etching as identifier text, narrowed by artist, then read each candidate's Matrix / Runout lines: the search matches loosely.

```bash
agent-discogs search release --artist "Nine Inch Nails" --barcode "<etching>" --release-type all
agent-discogs get identifiers @r847868 @r352665
```

Type the etching as Discogs writes it, and try each spelling (`TOWN HOUSE`, `TOWNHOUSE`) when one finds nothing. Compare every side with one listed variant; a match of one side is a lead.

Cost: 1 (the search) + 1 per candidate checked, any number of refs a command.

Would need: an exact identifier search (Discogs API limit).

### A3 Which is the original or the best-sounding pressing, with its mastering credits and runouts?

Status: works, costly

"Original" needs a scope: the first anywhere or in one country, on any format or one, retail only or promos and test pressings too. Take it from the request, else state the one you use. List the versions by listed date, search for editions the master lacks (rows with no `→ @m...`, or with another master's), then read the candidates' dates, notes, credits (Mastered By, Lacquer Cut By), runouts and companies (Mastered At, Pressed By) side by side:

```bash
agent-discogs get versions @m3719 --sort released --limit 100
agent-discogs search release "The Downward Spiral" --artist "Nine Inch Nails" --limit 100
agent-discogs get release @r847868 @r352665 -c -v
```

Replace the last two refs with your candidates. For the best sound, that is any edition, later remasters included. For the original, it is every row in scope that shares the earliest date, and every undated one: [Finding the Original Pressing](references/pressings-guide.md#finding-the-original-pressing) has the rules. Name one original only when the evidence rules out the others. Otherwise report the tie, the undated candidates and the pages you did not read: "Two 1994 retail CDs, @r... and @r..., tie for the earliest listed year; a promo has no date".

The best sound is a judgement: Discogs holds no ratings of it, only the credits, identifiers, companies and notes to base one on.

Cost: per master listed, 1 (its title; none with `--json`) + 1 per 100 versions; then 1 per 100 rows of the search + 1 per release compared.

Would need: credits, identifiers and companies on version rows (Discogs API limit).

### A5 What is catalog number X on label Y?

Status: works

```bash
agent-discogs search release --catno "INT-92346" --label "Nothing Records"
```

Several rows can share a catalog number: to match a copy, compare them as in A7.

Cost: 1 per 100 rows scanned (the default `--release-type official` filters client-side): 1 for a catalog number.

### A6 What are the identifiers and notes of this release?

Status: works

```bash
agent-discogs get release @r847868 -v
```

`-v` adds `Notes:`, the credits, the identifiers (barcodes, matrix/runout, label codes) and the companies; `get identifiers @r...` prints the identifiers alone.

Cost: 1.

### A7 The runout and the sleeve point to different editions: which one is this copy?

Status: works, costly (comparing the editions); not possible (checking the copy itself)

List the editions that share the barcode, then read what each entry says:

```bash
agent-discogs search release --barcode "606949235024" --release-type all --limit 100
agent-discogs get release @r847868 <other edition> -c -v
```

`<other edition>` is the ref of another row; add every edition listed, after any `Next page:`. Take each clue alone and note the entries it fits: the runout against `Matrix / Runout:`, the sleeve against the catalog number, format, country and `Notes:` (`--json` adds the image URLs, and every label and catalog number: text shows the first). Say where each clue comes from: the runout and the sleeve are what the user or a seller's photo shows, the entries what Discogs says of the edition. An entry that lists no runout is silent, not ruled out: only a documented mark the copy cannot have rules it out, and another stamper number alone is not one ([the checklist](references/pressings-guide.md#matching-a-copy-to-an-edition)).

- **One entry fits both clues, and the copy contradicts every other**: *confirmed*. While a rival lists no runout and nothing else rules it out: *probable*, and name the rival.
- **The runout fits only `@r847868`, the sleeve only the other edition**: *unresolved*. Say "The runout matches @r847868, but the catalog number on the sleeve matches ...; no edition I found has both", not either one alone. The photo may show another copy, the sleeve may be swapped, or Discogs may lack this variant. Ask for the runout, the disc's label and the sleeve of the same copy in one photo: it shows whether both clues belong together.
- **No runout to go by, or one that several entries carry**: the sleeve makes an edition *probable* at most, unless it contradicts every other. Ask for the whole runout, every side, or for another detail the entries differ on.

Why not the copy itself: Discogs describes editions, not the copy in hand or on sale, and no command compares a photo with an entry.

Cost: 1 per 100 rows found + 1 per edition compared.

Would need: identifiers and notes on search rows (Discogs API limit).

### E4 Resolve a stack of barcodes to releases

Status: works, costly

One search per barcode, digits only:

```bash
agent-discogs search release --barcode "606949235024" --release-type all
```

Reissues and other plants reuse a barcode and counterfeits copy it: keep every row, and report several as in A1. After an interruption, rerun the batch as it was: the barcodes still cached cost nothing.

Cost: 1 per barcode, so 60 barcodes a minute.

Would need: a search taking several barcodes (Discogs API limit).

### F1 Which release matches this folder of audio files?

Status: works, costly

Find the candidates, compare their track counts and running times, then the durations of the closest:

```bash
agent-discogs search release "The Downward Spiral" --artist "Nine Inch Nails" --release-type all
agent-discogs get release @r847868 @r352665 -c
agent-discogs tracks @r847868
```

`-c` prints each release's `Tracks: 14 (65:01)`: match it against the files' count and total time.

Cost: 1 (the search) + 1 per candidate; the tracklist is then cached.

Would need: a lookup by disc ID or durations (Discogs API limit).

### F2 Which year does Discogs list for the master of this release?

Status: works

```bash
agent-discogs get release @r352665 --master-year
```

`Master: @m3719 (1994)` answers with the year Discogs lists for the master: "Discogs lists 1994 for the master of this release". That is enough for a question about the year shown. It does not prove when the first edition came out: for that, use A3. With no year, say why:

- **`Master: @m3719` alone**: Discogs lists no year for the master. Unknown, not a date.
- **`Master: @m3719 · ✗ <why>`**, or a `✗` block in place of the release: the lookup failed, which says nothing about the date. Follow the error (`agent-discogs skills get core --ref errors`).
- **No `Master:` line**: the release has no master. Its own date is that of this edition; look for earlier ones with the search of A3.

Cost: 2 (the release and its master).
