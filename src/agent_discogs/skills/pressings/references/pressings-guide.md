# Pressings Guide

## The Master/Release/Version Model

A **release** is one product, a **master** a group of related releases that contributors fill by hand, a **version** a release in a master.

- **A master is not a complete discography.** An edition can be missing because nobody added it to the master or to Discogs. A release with no master has no `→ @m...` in its row: `search release` finds it, `get versions` cannot.
- **Its tracklist is that of one version**, the `Main release:` line of `get master @m...`, chosen to represent the group. That version can be a later edition, and it can lack a bonus track that another one has: read `tracks @r...` of the edition in question.
- **Its year is the one Discogs lists for the group.** It does not prove when the first edition came out.

## Finding the Original Pressing

The commands and their cost are in task A3 of SKILL.md.

1. **Set the scope**: which market, which format, retail copies only or promos and test pressings too. The first promo, the first retail LP and the first copy in one country can be three releases. When the request does not say, state the scope you use.
2. **List the versions by date**: `get versions @m3719 --sort released --limit 100`, to the last page. The sort brings the earliest listed dates together, which narrows the candidates. It does not choose among them.
3. **Do not filter on a guess.** `--year` keeps only the releases listed under that year, so it hides an earlier, a misdated or an undated one, and `--country` hides a first issue from another market. Filter by country or format only when the scope says so.
4. **Look outside the master**: `search release "<title>" --artist "<name>"`, and read the rows with no `→ @m...` and those that point to another master. When that master holds the same album, list its versions too.
5. **Compare the candidates**: `get release @r... @r... -c -v`. `Released:` can hold the month or day that breaks a tie. `Notes:` can give an approximate or conflicting date, or name an earlier issue. `Promo`, `Test Pressing`, `Reissue`, `Repress` and `Unofficial Release` in the format say whether a row is in scope. When editions differ in their tracks, `tracks @r...` of each shows it.

What the evidence can support:

- **Two rows with the same earliest date are a tie.** Name both. The order of the rows decides nothing.
- **A row with no year is undated**, not late: it can be the first. Look for a date in its notes, or list it as open.
- **`Added:` is the day the entry was added to Discogs**, not a release date.
- **Unread pages, a stopped scan or a failed lookup** leave the answer *unresolved* for that part. Say "the earliest dated edition I found", with the refs and what you did not read.

## Catalog Number, Barcode and Runout Searches

```bash
agent-discogs search release --catno "INT-92346"         # on the spine or label
agent-discogs search release --barcode "606949235024"    # digits from the packaging
agent-discogs search release --artist "Human League" --barcode "A3 TOWNHOUSE" --country UK --format LP --release-type all   # runout
```

`--barcode` is matched against a release's identifier text, so it finds matrix/runout etchings too, the one search that does. Other identifier types (label codes, for instance) have not been checked.

- **Type a barcode without spaces** (`602527826486`): `"6 02527 82648 6"` also matched an unrelated release. The value is matched as text, so the barcode without its check digit found the same releases.
- **Try each spelling of an etching**: Discogs writes some in more than one way (`TOWNHOUSE` and `TOWN HOUSE`), and one spelling can miss releases the other finds.

All three are leads, even when one row comes back: check it as in the next section.

## Matching a Copy to an Edition

A barcode, a catalog number, a label code or a plant mark can fit several editions. Each is a lead; marks read off the item decide.

1. **List the candidates.** Search the lead with `--release-type all`. The format, country and catalog number on the item shorten a long list, but a filter can hide a rival: before you confirm, read the list without them, to the last page, and add editions the master lacks.
2. **Compare the identifiers.** The `description` of a Matrix / Runout or a SID code usually names its side and variant; without one, do not guess the grouping. Compare the item with one whole variant at a time: every side of a record; the matrix, mastering SID and mould SID of an optical disc.
3. **Read the full profile only of those still in doubt**: imprint, company roles, packaging and the notes (`--include notes`), which hold the exceptions. It is the response step 2 read, so it is free while cached. Read every label and catalog number in `labels` before you call a sleeve different.
4. **Rule out on a contradiction only**: a documented mark the item cannot have. It must concern the same thing, such as the same side or the same role. A field that is left out is missing evidence, and the rival stays; the value `none` records that the mark is absent.
5. **Ask for what decides**: the inscription or photo on which the remaining candidates differ, such as "the whole side B runout, stamps and symbols included". When their entries differ on nothing, name them all.

```bash
agent-discogs search release --barcode "765449234620" --format CD --country US --catno "92346-2" --release-type all --limit 10    # step 1
agent-discogs get release @r847868 @r10521246 @r12453760 -c --include identifiers --include companies --json --max-requests 10    # step 2
agent-discogs get release @r847868 @r12453760 -c --include images --json    # step 5, only when a photo can decide
```

These three share the barcode, country and catalog number, so none of those proves which one a copy is:

| Entry | A Matrix / Runout | Pressed By |
|---|---|---|
| @r847868 | `92346-2 SRC**01 M2S3` | Specialty Records Corporation |
| @r10521246 | `[wea mfg. OLYPHANT Logo] W2510 5 IND 92346-2 02` | WEA Mfg. Olyphant |
| @r12453760 | `92346-2 SRC**01 ARC ✳M3 S14` | Allied Record Company |

- **It decides**: `OLYPHANT` in the matrix fits only @r10521246, and the other two list another matrix. That is *confirmed* once the whole variant fits and every edition the filters hid is contradicted too, *probable* while one lists no matrix.
- **A tie**: a photo that shows only `92346-2 SRC**01` fits @r847868 and @r12453760. Name both, *unresolved*, and ask for the whole matrix: is `ARC` anywhere in it?
- **Cut short**: a page not read, a ref that failed and any from the `stop_reason` on are rivals not examined. Say which, and confirm nothing yet.

| You find | It supports |
|---|---|
| Side A of variant 1 with side B of variant 2 of one entry | Perhaps a variant that entry does not list. Check the rest, and keep the rivals |
| Only another stamper or mother number | A variant, no evidence of another edition |
| Another company, engineer or job number in the runout | Probably a separate edition: look for its entry |
| A runout that fits one entry, and a rival that lists none | That entry is *probable*, unless another mark rules the rival out. Ask for a mark both document |
| A runout and a sleeve that fit one entry, and every rival lists a runout with another job number | That entry is *confirmed* |
| The label code of one brand beside the logo of another | The label is the imprint on the item. Report the code as printed |
| A SID code also seen on another plant's discs | No plant: codes belong to machines, and machines are sold |
| A runout that fits one entry and a sleeve that fits another | Two matches, reported apart (A7) |

**A mark names one step, not "the plant".** A record can be cut, plated and pressed by three companies (`Lacquer Cut At`, `Plated At`, `Pressed By`), and a disc glass mastered and pressed by two. The same company in another role is another fact. A company's profile can give the exceptions, such as a plant's logo on records it only plated: `get label @l27576` cuts it at 300 characters, `--json --full` does not. Contributors write profiles: check the claim (Checking a Source, `agent-discogs skills get core --ref discogs-domain`).

## Master Grouping Rules

Contributors decide what shares a master, along the Discogs guidelines below. They describe the usual case, so check the versions.

Releases usually share a master when at least two of these match: the artwork, the tracklist, the title (translations included), or being a variation of the same release: a reissue, repress, promo, color variant or special edition; an instrumental, remix or other-language version; another format.

Tracklists can differ, sometimes a lot. Albums, EPs and singles (remix singles included) are usually apart.

Separate masters:

- A compilation combining two albums cannot share a master with either individual album
- Double A-side singles with different track pairings get separate masters
- A release can only belong to one master
