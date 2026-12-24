# Discogs Domain Knowledge: Pressings

Genres, country, artists, labels, dates and how to check a source are in core's `references/discogs-domain.md`; condition grades in the marketplace skill.

## Contents

- [Formats](#formats)
- [Dates on the Packaging](#dates-on-the-packaging)
- [Unofficial Releases: Bootlegs, Counterfeits, Pirates](#unofficial-releases-bootlegs-counterfeits-pirates)
- [Identifiers](#identifiers)
- [What Makes Releases Unique](#what-makes-releases-unique)

## Formats

Format describes the sound carrier. Each distinct format of the same recording is a separate release.

### Physical formats

| Format | Notes |
|--------|-------|
| Vinyl | Generic vinyl record. Size specified separately (7", 10", 12"). |
| LP | A record with narrow grooves, up to 30 min/side. Alone it means 12", 33 rpm; other sizes and speeds exist. |
| 12" | Just the size. Wider grooves, generally under 15 min/side. No 12" singles before 1976. |
| CD | Pressed disc, professionally printed. Data side silver/gray or golden. |
| CDr | Recorded disc. Data side often light golden, silver, green or blue. Can look professionally printed. |
| Cassette | Includes details like C60, Dolby B in free text. |
| File | Digital. Qty = number of audio files. Bitrate in free text ("320 kbps"). |

**CD vs CDr**: the inner ring decides better than the color or the print. A CD usually has a pressing number or a manufacturer's name. A CDr has a type number (often with "74" or "80"), usually no IFPI code; an audio CDr can also have a barcode and etched numbers. Ask for a photo of the ring.

**Dating by format**: SID codes spread from 1994, printed barcodes from about 1979. Both are clues, no cut-offs: later releases can lack them.

### Format descriptions

Contributors tag what the release or a reliable source says ([§6.10-6.17](https://support.discogs.com/hc/en-us/articles/360005006654-Database-Guidelines-6-Format)). A tag that is missing is unknown, not "no".

| Description | What supports it |
|-------------|---------|
| Album, EP, Single, Maxi-Single | The release, its label or artist, a chart or independent sources call it that. Not its length or track count, which prove nothing |
| LP (description) | The kind of record. An LP can hold a compilation or a talk: it does not mean "album" |
| Compilation | A best-of or themed gathering of tracks, usually issued before. The release rarely has to say so (exceptions: §6.16.6) |
| Reissue | The release or an official source says so, or the same work was issued before, on any format; reused tracks alone are not enough. A first issue can reach countries at different times: roughly 18 months is a guide, no cut-off |
| Repress | Pressed again from the original master disc, a part used in manufacturing, not a Discogs master. Stamped formats only |
| Promo | Its print or a reliable source says it is one. A retail copy with a promo sticker, a stamp or a cut corner is still the retail release |
| Test Pressing | It is clearly marked as one |
| White Label | No printing on either center label, of any color; a stamp, a small sticker or handwriting usually does not change that. A label that is white is not enough |
| Limited Edition | The word "limited" on the release or in reliable marketing |
| Numbered | Copies carry a number ("142 of 500"). That alone does not make it limited |
| Unofficial Release, Partially Unofficial | A contributor tagged it: see [Unofficial Releases](#unofficial-releases-bootlegs-counterfeits-pirates) |

**Reissue and Repress are two claims**, and each needs its own evidence. A later year shows neither. Both tags can apply to one release.

### Format strings

`get release` prints each entry as `Qty×Format (Description, Description, Free Text)`, separated by `;`, without a quantity of 1: `2×Vinyl (LP, Album, Reissue, 180g, Gatefold); CD (Album)`. Search, `releases` and `versions` rows keep Discogs' flat list (`Vinyl, LP, Album`). Free text holds details such as color (Red), weight (180g) or tape (C60, Dolby B). Packaging (Digipak) belongs there only when it tells editions apart, else in the notes: read both.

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

## Dates on the Packaging

What each kind of date means: Release Dates in core's `--ref discogs-domain`. The words beside a date tell its kind; its place, its order and its age do not. A schematic example, two dates on the obi (paper strip) of a Japanese CD:

| The collector reads | Report |
|---|---|
| `91.6.21` and `93.6.20`, nothing else | No release date yet. Ask for the full line around each date, or a photo of the strip |
| `91.6.21 発売` (on sale) and `93.6.20 まで` (until) | Released 1991-06-21, for this edition. Something ends on the other date: quote it, and ask what the line says before it |
| `Ⓧ 91.6.21` and `Ⓨ 91.7.21` | Both open: quote them as printed, and say that the marks are not explained |

On other strips, collectors read such a date as the end of a [price](https://www.discogs.com/forum/thread/87307#1143692) and of a [rental ban](https://www.discogs.com/forum/thread/87307#1147134): leads, not a decoder.

## Unofficial Releases: Bootlegs, Counterfeits, Pirates

"Unofficial Release" is a tag contributors give to releases that may not adhere to usual copyright laws, those legal where they were sold but not approved by the rights holders included ([§6.15](https://support.discogs.com/hc/en-us/articles/360005006654-Database-Guidelines-6-Format)). It records an opinion: no ruling, and no check of a copy.

- **`--release-type unofficial`** keeps the tagged releases: bootlegs, counterfeits and pirates alike.
- **`--release-type official`** (the default of `search`; `get versions` and `get collection` default to `all`) keeps all the others. It means **no "Unofficial Release" tag, not verified authorization**: an unofficial release nobody tagged is in it.
- **"Partially Unofficial"** is a separate tag, for a release that holds some unlicensed material, a promo included. Alone, it counts as `official`; a release with both tags is `unofficial`. List them with `--release-type all --format "Partially Unofficial"`.

No field tells the kinds apart. Discogs' own definitions are approximate, and signals prove nothing alone:

| Kind | Discogs' definition | Signals |
|------|------------|--------------------|
| Bootleg | An unauthorized recording of a live performance or broadcast | Its own title; no master, or one with tagged versions only; notes that name a concert |
| Counterfeit | An unauthorized copy packaged to look like the original | In the original's master (`→ @m...`), with its label name and catalog number |
| Pirate | An unauthorized copy, usually packaged differently | In the original's master, with a local label and catalog number, or a compilation of issued recordings |

Collectors use "bootleg" more widely: here, for unreleased live or studio material; for others, for anything unofficial. Say which sense you use, and keep the recorded tag apart from your reading of it.

Which question is it?

- **All unofficial releases**: `--release-type unofficial` lists what is tagged. Report them as unofficial releases, never as bootlegs.
- **Bootlegs**: the same list only holds the candidates. Check each one before you report it or count it.

### How to check

1. **Find the master.** A search row ends in `→ @m...` (JSON `master`); `get release` prints `Master: @m...`. The text rows of `get collection`, `--distinct release` included, never name the master: add `--json` and read `master` there, instead of looking up each release. (`--distinct master` names it in text too, but its rows are albums: keep the candidates one per release.) No master says nothing about the kind: skip to step 3.
2. **Look for untagged versions in that master**, once per master. `get versions @m... --release-type official --limit 5 --json` is a client-side scan: 1 request per 100 versions read, until 5 rows are kept or the list ends. Skip the rows whose format lists "Partially Unofficial" and read on with `next_cursor` (`--after <next_cursor>`; as text, run the printed command) until another row comes or `next_cursor` is `null`.
   - **An untagged row**: a release to compare with, not proof of an authorized one. The same tracks point to a counterfeit or a pirate; a live or studio extra does not.
   - **None, at the end of the list** (`next_cursor` `null`, not `capped`), as in `@m563536` ("Woodstock 94"): nothing to compare with. The recordings decide.
   - **None, and the scan stopped early** (`--max-requests`, a 429): nothing yet. Finish it, or leave the release *unresolved*.
3. **Check the recordings** of each release left. Do its notes and tracklist (`get release @r... -v`) name a concert, a broadcast, a demo or a session? Then look for an untagged release of it (`search master "<title>" --artist "<name>"`, `search release --track "<track>" --artist "<name>"`) and compare the tracklists. Discogs does not say whether a recording was ever issued officially: the answer can take the artist's official discography, or the disc and its sleeve.
4. **Counterfeit or pirate**, when it matters: compare the label and catalog number with those of the untagged versions. The same ones point to a counterfeit, local ones to a pirate; a photo of the item settles more than the entry.

**None of these settles the kind or the authorization alone**: a shared tracklist (another recording can have it), a demo (labels issue them too), a missing master (maybe nobody made one), `Not On Label` (artists self-release), `CDr` or `Live` in the format. A spoken biography or interview (`Non-Music`) can carry the tag too: list it apart.

### Reporting bootlegs

Report each group apart, with the terms of Reporting Results in `agent-discogs skills get core`, and give the evidence that decided or the check that is missing:

- **Confirmed**: the notes or the tracklist identify the recording, and a source says that it was never officially issued. Example: "the notes give the concert and date, and the band's site says that no recording of it was released".
- **Probable**: the notes identify live or studio material and the finished scans found no untagged release of it, but no source says that it was never issued. A discography that leaves it out is no proof.
- **Unresolved**: the evidence fits several kinds, or a check is missing or failed. Name the evidence that would decide, and leave the release out of the confirmed count.
- **Counterfeits and pirates** you identified: list them apart, outside every bootleg total.

Count releases and copies apart: "2 confirmed bootlegs (3 copies), 1 probable, 1 unresolved; 1 counterfeit left out" is an answer; "5 bootlegs" from the unofficial list is not. When the candidates come from a stopped scan or from a page of a longer list, the counts cover that part only: say so, and never call them all the bootlegs.

## Identifiers

The Barcodes & Other Identifiers section captures various codes found on releases.

| Type | What it is |
|------|-----------|
| Barcode | UPC/EAN from packaging, `(Printed)` or `(Scanned)`. Generally none before 1979: a clue to the date, no proof. |
| Matrix / Runout | Stamped or etched in a record's runout or a disc's inner ring: one string per side or layer, grouped by variant. |
| Matrix (Label) | Printed on the label of the record. |
| Mastering SID Code | On optical discs, "IFPI L...". Added in glass mastering. Phased in from 1994: a disc without one can be later. |
| Mould SID Code | The same, with another first character after "IFPI". Added in pressing. |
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

A rights society is at best a clue to the market, never to where the release was made: ASCAP, BMI, SESAC (USA); GEMA, GVL (Germany); PRS, MCPS (UK); SACEM (France); JASRAC (Japan); SOCAN (Canada); BUMA/STEMRA (Netherlands); SIAE (Italy); SGAE (Spain); SUISA (Switzerland). A BMI credit can appear on a non-US release.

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
