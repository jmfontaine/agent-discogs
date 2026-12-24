# Pressings Guide

## The Master/Release/Version Model

### Master Release
A **master** is a group of related releases, like a folder that contributors fill by hand.

- Example: "The Downward Spiral" by Nine Inch Nails (master ref `@m3719`)
- **Not a complete discography.** An edition can be missing because nobody added it to the master or to Discogs. A release with no master has no `→ @m...` in its row: `search release` finds it, `get versions` cannot.
- **Its tracklist is that of one version**, the `Main release:` line of `get master @m...`, chosen to represent the group. That version can be a later edition, and it can lack a bonus track that another one has: read `tracks @r...` of the edition in question.
- **Its year is the one Discogs lists for the group.** It does not prove when the first edition came out.

### Release
A **release** represents a specific physical or digital product — a particular pressing with a specific label, catalog number, country, format, and year.

- Example: "The Downward Spiral" — 1994 US Nothing Records INT-92346 Vinyl, LP
- Example: "The Downward Spiral" — 2017 US The Bicycle Music Company 180g 2xLP
- Contains: full details including tracklist, label credits, identifiers, community data, marketplace info

### Version
A **version** is simply a release that belongs to a master. `get versions @m...` lists the pressings in the group, not every pressing that exists.

## When to Use Master vs Release

| You want to... | Use |
|----------------|-----|
| List the pressings grouped as one album | `search master` → `get versions @m3719` |
| Find editions outside the master | `search release` with the title and `--artist`: rows with no `→ @m...`, or with another master's |
| Find a specific pressing | `search release` with filters |
| Compare pressings across countries | `get versions @m3719 --country US` vs `--country UK` |
| Get details of one pressing | `get release @r847868` |
| See the tracklist of the main release | `get master @m3719` |
| See the tracklist of one edition | `tracks @r847868` |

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

When you have a catalog number, a barcode or a runout etching, these are the most precise search methods:

```bash
# Catalog number — often printed on the spine/label of a record
agent-discogs search release --catno "INT-92346"

# Barcode — digits from the packaging, without spaces
agent-discogs search release --barcode "606949235024"

# Runout — text etched in the vinyl's matrix/runout area
agent-discogs search release --artist "Human League" --barcode "A3 TOWNHOUSE" --country UK --format LP --release-type all
```

`--barcode` is matched against a release's identifier text, not only as a UPC/EAN: it finds pressings by their matrix/runout etching too, the one search that does. Other identifier types (label codes, for instance) have not been checked.

- **Type a barcode without spaces** (`602527826486`): `"6 02527 82648 6"` also matched an unrelated release. The value is matched as text, so the barcode without its check digit found the same releases.
- **Try each spelling of an etching**: Discogs writes some in more than one way (`TOWNHOUSE` and `TOWN HOUSE`), and one spelling can miss releases the other finds.

A catalog number or barcode usually returns very few results; a runout can match several pressings, so compare `get identifiers @r...` of each with the disc before calling one confirmed.

## Same Barcode, Different Plant

Two pressings can share a barcode, a catalog number and a country and still come from different plants. One command, 1 request per release, reads the evidence (these two refs only show the syntax: their catalog numbers differ):

```bash
agent-discogs get release @r847868 @r352665 -c -v
agent-discogs get release @r847868 @r352665 -c -v --json    # the same, plus the image URLs
```

1. Compare the `Companies:` lines: `Pressed By`, `Glass Mastered At`, `Manufactured By`, `Made By`, `Lacquer Cut At`. The same company under another role is another fact, not a repeat.
2. Compare the `Matrix / Runout:` lines: a plant often leaves its own mark there.
3. When the text does not decide, take the `images` of the `--json` document: each `uri` is a full-size photo (`type` `primary` or `secondary`), often of a label or a runout. Discogs does not say what an image shows, so give the user the links, or open them if you can.

A company Discogs does not list is unknown, not different: `(no companies listed)` proves nothing. Match the plant with the disc in hand before calling a pressing confirmed. `-v` holds the companies, identifiers and full-size image URLs, so this comparison does not need `--json --full`.

## Common Pressing Attributes

- **Country**: The distribution/sales market, not the manufacturing location (for that, compare the companies: [Same Barcode, Different Plant](#same-barcode-different-plant))
- **Catalog Number (catno)**: Label's identifier for this pressing
- **Format**: Physical format and descriptions (Vinyl, LP, CD, 180g, Reissue, etc.). `get release` prints one entry per physical format, separated by `;`: the quantity when above one, the name, then descriptions and free text in parentheses, e.g. `2×Vinyl (LP, Album, 180g, Gatefold); CD (Album)`. Search, releases and versions rows keep Discogs' flat list (`Vinyl, LP, Album`).
- **Label**: The label that released this pressing

## Master Grouping Rules

Contributors decide what shares a master, along the Discogs guidelines below. They describe the usual case, so check the versions.

### Same master

Releases usually share a master when at least two of these match: the artwork, the tracklist, the title (translations included), or being a variation of the same release, such as:
- Reissues, represses, promos, colored vinyl variants, special editions
- Instrumental versions, remixes, multilingual versions
- Format changes (CD version of an LP album)

Tracklists can differ, sometimes a lot. Format descriptions usually align: Album versions together, EP versions together, Single/Maxi-Single versions together (including remix singles).

### Separate masters

- A compilation combining two albums cannot share a master with either individual album
- Double A-side singles with different track pairings get separate masters (e.g., "White Horse / So Wie So" vs "White Horse / Sunshine Reggae")
- A release can only belong to one master

### Practical implication

For the versions of an album, use `search master` then `get versions`, and add a `search release` when an edition outside the master would change the answer. When searching for a specific single that may have variant B-sides, use `search release` with filters instead.

## Tips

- The same album can have hundreds of releases across different countries, formats, and years
- Reissues and remasters may have different audio quality
- Catalog numbers are the most reliable way to identify a specific pressing
- Use `get versions` with `--country` and `--format` filters to narrow down large version lists
