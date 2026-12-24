# Discogs Domain Knowledge: Pressings

Genres, country, artists, labels, dates and how to check a source are in core's `references/discogs-domain.md`; condition grades in the marketplace skill.

## Contents

- [Formats](#formats)
- [Unofficial Releases: Bootlegs, Counterfeits, Pirates](#unofficial-releases-bootlegs-counterfeits-pirates)
- [Identifiers](#identifiers)
- [What Makes Releases Unique](#what-makes-releases-unique)

## Formats

Format describes the sound carrier. Each distinct format of the same recording is a separate release.

### Physical formats

| Format | Notes |
|--------|-------|
| Vinyl | Generic vinyl record. Size specified separately (7", 10", 12"). |
| LP | Long Player. Implies 12", 33 RPM, narrow grooves (up to 30 min/side). |
| 12" | Just the size. Wider grooves, under 15 min/side. No 12" singles before 1976. |
| CD | Pressed disc. Silver/gray or golden data side. Has IFPI SID codes (post-1994). |
| CDr | Burnt disc. Light golden/green/blue data side. No pressing plant codes. |
| Cassette | Includes details like C60, Dolby B in free text. |
| File | Digital. Qty = number of audio files. Bitrate in free text ("320 kbps"). |

**LP vs 12"**: LP means narrow grooves for longer play time. 12" means wide grooves for louder, shorter cuts.

**CD vs CDr**: Check the inner ring (CD matrix). Pressed CDs have pressing numbers, manufacturer names, and IFPI SID codes. Burnt CDrs have only a type number (often containing "74" or "80").

### Format descriptions

Descriptions qualify a format. Common ones and what they mean:

| Description | Meaning |
|-------------|---------|
| Album | Full-length release. Must be declared on the release or by official sources. |
| EP | Extended play. Must be labeled as such. |
| Single | Must be labeled as such. |
| Maxi-Single | Must be labeled as such. |
| LP (description) | Long-playing record. Does not imply "album" on Discogs. |
| Compilation | Tracks gathered from multiple previously released sources (best-of, themed). |
| Reissue | Content previously released, often on a different format or after a gap (>~18 months). |
| Repress | Re-pressed from the original master disc. Only applies to stamped/pressed formats. |
| Promo | Explicitly marked as promotional (DJ copy, Demonstration, etc.). |
| Test Pressing | Limited run to verify sound quality. Must be marked as such. |
| White Label | Center labels are blank (any color). No mechanically applied print. |
| Limited Edition | Only when "limited" or "limited edition" appears on the release. |
| Numbered | Edition is numbered (e.g., "142 of 500"). |
| Unofficial Release | Made without copyright holder consent. Covers bootlegs, counterfeits, pirates alike; see [Unofficial Releases](#unofficial-releases-bootlegs-counterfeits-pirates) to tell them apart. |

**Reissue vs Repress**: A reissue can cross formats (CD reissue of an LP). A repress must use the original master disc on the same pressed format. Both tags can coexist.

### Format strings

`get release` prints each entry as `Qty×Format (Description, Description, Free Text)`, separated by `;`, without a quantity of 1: `2×Vinyl (LP, Album, Reissue, 180g, Gatefold); CD (Album)`. Search, `releases` and `versions` rows keep Discogs' flat list (`Vinyl, LP, Album`). Free text holds details such as color (Red), packaging (Digipak), weight (180g), bitrate (320 kbps) or tape (C60, Dolby B).

### Track positions

A position places a track within its release. It does not prove the format: read `Format:`. Usual patterns:

| Pattern | Usual meaning |
|---------|--------|
| A1, B2, C1 | Sides of a record or cassette, or programs of an 8-track |
| 1, 2, 3 | No sides: CD or digital |
| 1-1, 2-1 | Multi-disc set (disc-track) |
| 3.1, 3.2; A3a, A3b | Sub-tracks (e.g., songs within a DJ mix) |
| Video 1 | Enhanced CD bonus content |

To count songs, tracks or appearances: `agent-discogs skills get tracks --ref track-research`.

## Unofficial Releases: Bootlegs, Counterfeits, Pirates

Discogs tags bootlegs, counterfeits and pirate copies alike with the format description "Unofficial Release", and `search --release-type unofficial` returns all three. No field tells them apart: which kind a release is remains a judgement call, made from the signals below. Discogs records none of it.

"Partially Unofficial" is a separate description: `--release-type unofficial` does not return those releases, and `official` (the default of `search`; `get versions` defaults to `all`) keeps them. List them with `--release-type all --format "Partially Unofficial"`.

| Kind | What it is | Signals on Discogs |
|------|------------|--------------------|
| Bootleg | Material never officially released: live recordings, demos, outtakes, unreleased films | Its own title, and either no master or a master with no official versions; often `Not On Label (Artist)` or an invented label |
| Counterfeit | A copy of an official release made to pass as genuine | Grouped under the official release's master (`→ @m...`); the official label name and catalog number copied (e.g. "Island Records" ILPSD 8012 LPs under @m3719) |
| Pirate | An unauthorised copy of official content that does not pretend to be genuine | Under the official master too, usually with a local label and catalog number (e.g. Russian or Indonesian cassettes) |

Which question is it?

- **All unofficial releases**: `--release-type unofficial` is the answer. Report them as unofficial releases, never as bootlegs.
- **Bootlegs**, unreleased live or studio material: the same list only holds the candidates. Check each one below before you report it or count it.

### How to check

1. **Find the master.** A search row ends in `→ @m...` (JSON `master`); `get release` prints `Master: @m...`. The text rows of `get collection`, `--distinct release` included, never name the master, even when there is one: add `--json` and read `master` there, instead of looking up each release. (`--distinct master` names it in text too, but its rows are albums: keep the candidates one per release.) When the release has none, there are no versions to compare, and that alone says nothing about the kind: skip to step 3.
2. **See whether that master has official versions.** `get versions @m... --release-type official --limit 5 --json` keeps the versions whose format does not list "Unofficial Release". It is a client-side scan: 1 request per 100 versions read (usually 1; as text, 1 more for the header title), until 5 rows are kept or the list ends. Skip the rows whose format lists "Partially Unofficial": `official` keeps them, but they are not evidence that the master has official versions, since Discogs tags releases that may not adhere to usual copyright law with either description (inspect such a release's notes, `get release @r... -v`, and tracks, `tracks @r...`, before classifying it). Any other row is official; promo, advance and test-pressing copies count too, since the label issued them. If every row shown lists "Partially Unofficial", continue with the `next_cursor` (`--after <next_cursor>`; as text, run the printed `Next page:` / `Continue scan:` command) until a row qualifies or `next_cursor` is `null`. One official row is enough: the unofficial releases under that master copy official content, so they are counterfeits or pirates, not bootlegs. No official row by the end of the list (`results` empty or only "Partially Unofficial", `next_cursor` `null`, not `capped`) makes a bootleg likely; the recordings decide (step 3). A scan that stopped before the end of the list (`--max-requests`, a 429) with no official row proves nothing: finish it, or leave the release unresolved. `get versions @m563536` ("Woodstock 94") lists dozens of bootlegs of Nine Inch Nails' 1994 Woodstock set, every one "Unofficial Release".
3. **Check the recordings** of each release left. Read its notes and tracklist together (`get release @r... -v`): do they name a concert, a broadcast, a demo or a session? Then look for an official release of the same title or tracks (`search master "<title>" --artist "<name>"`, `search release --track "<track>" --artist "<name>"`; `search release` keeps official releases by default) and compare tracklists. A match whose format lists "Partially Unofficial" is no more evidence here than in step 2: look for another, or leave the release unresolved. No flag does this comparison, and Discogs does not say whether a recording was ever released officially: it can take the artist's official discography, or the disc and its sleeve. A format name or description (`CDr`, `Live`, `Unofficial Release`) is never enough.
4. **Counterfeit or pirate**, when it matters: compare the release's label and catalog number with those of the official versions found in step 2 (for a release with no master, `get versions` of the official master found under Traps). The official label name and catalog number copied point to a counterfeit; a local label and catalog number to a pirate.

Several releases often share a master: check each master once (a repeat is usually cached anyway).

### Reporting bootlegs

Report each group apart, with the terms of Reporting Results in `agent-discogs skills get core`, and give the evidence that decided or the check that is missing:

- **Confirmed**: the notes or the tracklist identify the recordings as unreleased live or studio material, and no official release found carries them. Example: "the notes give the concert and date, and none of the artist's official live releases has that show".
- **Probable**: the evidence favors a bootleg but does not name the recordings: its own title and a finished versions scan with no official row, and notes that do not say where the tracks come from.
- **Unresolved**: the evidence fits several kinds, or a check is missing: a versions scan that stopped early without an official row, a failed lookup, or only no master, a label name or a format description to go by.
- **Counterfeits and pirates** you identified are not bootlegs: list them apart and leave them out of every bootleg total.

Count releases and copies apart: two copies of one pressing are 1 release and 2 copies. "2 confirmed bootlegs (3 copies), 1 probable, 1 unresolved; 1 counterfeit left out" is an answer; "5 bootlegs" from the unofficial list is not. When the candidates come from a stopped scan or from a page of a longer list, the counts cover that part only: say so.

### Traps

- **A counterfeit with no master** slips past the master check. Compare its title and tracklist (`tracks @r...`) with the official release's (`search master "<title>" --artist "<name>"`, then `get master @m...`): the same album under the same title is a counterfeit or a pirate.
- **An invented label name does not by itself make a counterfeit.** Bootlegs and pirates use invented labels too. A compilation whose title and tracklist match no official release is not a counterfeit, but that alone does not make it a bootleg either: check its recordings (`get release @r... --verbose` for the notes, which often say where the tracks come from; `tracks @r...` for live or demo versions, compared with the artist's official masters). Live sets, demos and outtakes make it a bootleg; officially released recordings in a new sequence make it a pirate.
- **A spoken biography or interview disc** can carry the tag and have no master (`Non-Music` among its genres, `Interview` among its styles). It holds no unreleased live or studio material: list it apart, outside the bootleg total.
- **`Not On Label (Artist)` does not by itself make a bootleg.** Counterfeits and pirates carry it too; the master and the recordings decide.

## Identifiers

The Barcodes & Other Identifiers section captures various codes found on releases.

| Type | What it is |
|------|-----------|
| Barcode | UPC/EAN from packaging, `(Printed)` or `(Scanned)`. No barcodes before 1979. |
| Matrix / Runout | Stamped or etched in a record's runout or a disc's inner ring: one string per side or layer, grouped by variant. |
| Matrix (Label) | Printed on the label of the record. |
| Mastering SID Code | On optical discs since 1994, starts with "IFPI L". Added in glass mastering. |
| Mould SID Code | On optical discs since 1994, "IFPI" and another first character. Added in pressing. |
| Label Code | "LC" and digits, assigned by GVL. |
| ISRC | International Standard Recording Code. Per-track identifier. |
| Rights Society | Organization administering copyright (e.g., ASCAP, GEMA). |
| SPARS Code | Three-letter code on CDs indicating recording/mixing/mastering chain (AAD, ADD, DDD). |

To use them on a copy: [Matching a Copy to an Edition](pressings-guide.md#matching-a-copy-to-an-edition). The rules below are from [Database Guidelines §5](https://support.discogs.com/hc/en-us/articles/360005054893-Database-Guidelines-5-Barcodes-Identifiers).

- **Quote a value as printed**, zeros and spaces included, with the source its parentheses name: printed, scanned, a sticker. Another sticker added after manufacture is not another edition (§5.11).
- **A label code is not the label.** [GVL](https://gvl.de/en/faq/what-purpose-label-code) calls it a label identifier, now of six digits. §5.2.b says four or five digits, for a rights holder, and that it does not identify the label. Take the label from the imprint, and judge no code by its length.
- **A SID code alone names no company or role** (§5.12): it stays with its machine when a plant is sold.
- **A company, engineer or job number that differs in the runout** points to a separate release; a minor difference is a variant of the same one (§5.2.o).
- **Community leads, not rules**: lists of [label codes](https://www.discogs.com/group/thread/524527) and [US CD plants](https://www.discogs.com/lists/US-CD-Manufacturing-Plants/556300), notes on [runouts](https://www.discogs.com/group/thread/809347), and [Specialty's vinyl exceptions](https://www.discogs.com/label/27576-Specialty-Records-Corporation). They change: look the entry up again before you rely on it.

### Rights society hints

Rights society codes on a release can hint at the country of origin, though they are not definitive: ASCAP, BMI, SESAC (USA); GEMA, GVL (Germany); PRS, MCPS (UK); SACEM (France); JASRAC (Japan); SOCAN (Canada); BUMA/STEMRA (Netherlands); SIAE (Italy); SGAE (Spain); SUISA (Switzerland). A BMI credit can appear on a non-US release.

## What Makes Releases Unique

Two copies are the same release unless they differ in a way that can be identified by examining the item. Differences that make a release unique:

- Different label or catalog number. A different barcode or matrix alone may not be enough ([§1.4](https://support.discogs.com/hc/en-us/articles/360005006334-Database-Guidelines-1-General-Rules#Unique_Releases))
- Different country of distribution
- Different format (Vinyl vs CD, LP vs 12")
- Different tracklist or track order
- Different artwork or packaging (when identifiable)
- Color vinyl variants
- Promo vs retail versions (when marked)

Differences that do **not** make a release unique:

- Different stamper numbers, or another mix of runout variants, from the same edition
- Manufacturing tolerance in label paper or ink shade
- Mislabeled sides (correct labels on wrong sides)
- Unintended vinyl color variation from stock
- Cut-out marks, price stickers, or post-manufacture defacement
