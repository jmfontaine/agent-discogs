# Track Research

How to read tracklists and credits across releases, and what the answer can claim. The recipes that use these rules are in the Tasks of SKILL.md.

## Contents

- [The Comparison Set](#the-comparison-set)
- [From Master to Tracklist](#from-master-to-tracklist)
- [Reading a Tracklist](#reading-a-tracklist)
- [Reading Track Credits](#reading-track-credits)
- [Artist Identity](#artist-identity)
- [Settling a Doubtful Credit](#settling-a-doubtful-credit)
- [Both Directions of a Remix](#both-directions-of-a-remix)
- [Comparing Titles](#comparing-titles)
- [Durations](#durations)
- [Grouping Appearances](#grouping-appearances)
- [What Stays Unread](#what-stays-unread)

## The Comparison Set

"Non-album", "bonus" and "exclusive" say that a track is absent from something. Name that something first:

| Claim | Compare with | Read |
|---|---|---|
| Non-album track | The albums, and which edition of each | `search master --artist "<name>" --format Album --limit 100`, then the editions that a track search returns |
| Bonus track | One baseline edition, usually the first in the home country | `tracks` of the baseline and of the edition in question |
| Only on this release | Every release that matches the title | `search release --track "<title>" --release-type all`, once with `--artist` and once with `--credit` |

- **The Album tag is broad.** It is on remix albums, live albums and deluxe sets too. Drop the rows the question does not mean, and say which.
- **A deluxe edition can hold the B-sides.** The same track is then non-album against the original edition and an album track against the deluxe one. State both.
- **Official or not.** `search` drops unofficial releases by default, `get versions` keeps them. Say which one the claim covers.
- **Bonus is a word on the release, or your comparison.** `[Bonus Track]` in a title or a heading such as `Bonus Tracks` is the first; an extra title against the baseline is the second. Contributors may record it in `Notes:` only (`get release @r... -v`).

## From Master to Tracklist

A master shows the tracklist of one of its releases, the `Main release:` line of `get master @m...`. A bonus track, a missing track or another running order on the other editions does not show there.

1. `search master --track "<title>" --artist "<name>" --limit 100`: one row per album or single.
2. `get master @m...`: the main release's tracklist and ref, for a first look or as a baseline.
3. `get versions @m... --limit 100`: the editions. Narrow them with `--country`, `--format` or `--year`.
4. `tracks @r... @r...`: the tracklists that decide, any number of refs, 1 request each.

To skip steps 2 and 3 when you know the title, `search release --track "<title>" --title "<album>"` returns the editions that carry it, 100 a request. Releases with no master only show in `search release`: their rows do not end in `→ @m...`.

`tracks`, `get credits` and `get release` of one ref read the same response: the first costs 1 request, the others none while it is cached.

## Reading a Tracklist

A suite prints as an index line with its parts indented under it. From `tracks @r1156598`:

```
  Lizard (22:24)
    Ba. Prince Rupert Awakes (4:34)
    Bb. Bolero - The Peacock's Tale (6:30)
    Bc. The Battle Of Glass Tears (Including:) (10:55)
    Bc1. Dawn Song
```

- **Index line** (`Lizard`): the whole work, often with no position of its own. With `--json` it has `"type": "index"` and its parts are in `sub_tracks`: walk them too, or you miss `Prince Rupert Awakes`.
- **Heading**: text with no position, duration or parts (`"type": "heading"`), such as `Remixes, B-Sides, Demos And Non Album Tracks`. It describes the tracks below it and is not a track.
- **Position**: as the release writes it: `A1`, `7`, `2-5` (disc 2, track 5), `Ba` or `3.2` (parts). It means something on that release only: quote it with the ref.
- **Track artist**: `4. <artist> [@a...] - <title>` on a release by several artists. With none, the artist is the release's, in the header.
- **Hidden tracks** can be parts of the last track (`3.3`) or follow silent ones. `(silence)` and `(no audio)` are entries with positions of their own, which `get release @r... -c` counts: leave them out when you compare songs.

## Reading Track Credits

`get credits @r...` prints a line per role. From `@r1156598`: `Vocals: Gordon Haskell [@a...], Jon Anderson [@a...] (Ba)`.

- **A number before the ref is part of the name, the parentheses after the ref are positions.** `Coil [@a...] (2)` is Coil on track 2; `Coil (2) [@a...] (5)` is another artist, named `Coil (2)`, on track 5. With no ref, `Coil (2)` can be either: `get credits @r... --json` keeps `name` and `tracks` apart.
- **Positions** limit the credit to those tracks: `(Ba)`, or a range as Discogs writes it, `(1 to 4, 6)`. Expand the range on that release's own tracklist: tracks 1, 2, 3, 4 and 6.
- **Credits on parts are included**, with the position of the part.
- **Brackets qualify the role**: `Remix [Reproduced By]` is a `Remix` credit, and one role can print as several lines. Read every line that starts with the role.

| Credit | Looks like | What it supports |
|---|---|---|
| Track-specific | `Jon Anderson [@a...] (Ba)` | This artist, in this role, on this track |
| No positions | `Gordon Haskell [@a...]` | The role on the release. It covers all tracks, or contributors did not know which: Discogs leaves the field empty in both cases. It places nobody on a given track |
| Unlinked | `Written By: Lennon-McCartney (A1)` | The text printed, on that track, tied to no artist. `Written By`, `Artwork By`, `Photography`, `Executive Producer` and `Other` never link and reach no discography; `Written-By`, with a hyphen, links |
| Uncredited | `Vocals [Uncredited]: ...` | A contributor's outside source, not the release. Say so |
| Missing | No line | Nothing: nobody entered it |

- **A release credit with no positions hides those of its track credits**, for the same artist and role. `get credits @r... --json --full` keeps them, under `track_credits`.
- **The name shown is the artist's main name**, not always the one printed: `name_variation` in the same `--json --full` holds that. Other text in brackets can be a contributor's description, and the notes can say that the sleeve gives names without roles. Read them (`get release @r... -v`) before you say "the sleeve credits".

## Artist Identity

Compare `[@a...]` refs, in the header, before the track titles and on the credit lines, never names:

| Relation | Refs | Example |
|---|---|---|
| Name variation | The same: one artist, spelled as the release does | `D. Bowie`, or `Bowie*` in a search row |
| Alias | Two, of one person or group | David Robert Jones and David Bowie |
| Namesake | Two, of different artists | `Coil` and `Coil (2)` |
| Membership | One for the person, one for the band | Robert Fripp and King Crimson |

```bash
agent-discogs search artist --anv "David Robert Jones"   # both refs: the text alone does not decide
agent-discogs get artist @a10263                         # profile, sites, members: enough for most namesakes
agent-discogs get artist @a10263 --json --full           # only when a link decides: aliases, groups, name_variations
```

1. Report the name and ref the release credits. A 1965 single that prints "Davy Jones" is credited to David Robert Jones [@a1240431]: say "an alias of David Bowie", and do not replace the ref with his.
2. Drop a `(2)` from the name you show if you like, never the ref.
3. `--json --full` holds the links that exist, and leaves the others out or `null`. A missing link does not show that two refs are different people.
4. Never carry a credit over: from one release or edition to another, or between a member and the band. A remix credited to a member is not the band's.

## Settling a Doubtful Credit

| In doubt | Can settle it | Leave it open when |
|---|---|---|
| Whether two refs are one person | Artist details: a link, or a profile that says so | Only the names agree |
| Who an unlinked name is | A linked credit for the same job and track, or the full name in the booklet | Several artists fit |
| Which tracks a credit covers | `Notes:`, then the booklet of that edition | It lists names without tracks, or is another edition's |
| Whether someone missing took part | `Notes:`, then the booklet | There is none to read: "not credited on Discogs" is all you can say |

The booklet is the user's copy, or a scan among the release's images (`get release @r... --json --include images`): ask the user to read it. Without it, report the credit as Discogs has it, call the rest *unresolved*, and name what would decide.

## Both Directions of a Remix

| Question | The artist is | Start | The answer is |
|---|---|---|---|
| What did X remix? (G10) | The remixer | `get releases @a... --role Remix` | Tracks where X is on the `Remix` line; their artist is someone else, or X |
| Who remixed X? (G11) | The one remixed | `search release --artist "X" --track "<title>"` | The other names on the `Remix` line, with their positions |

Read three things on the release: the `Remix` line (who), its positions (which tracks), and the artist of those tracks (whose recording). A version name such as `(Precursor)` says that a track is another version, not who made it, and a name in a title (`(X Remix)`) is a lead until the credit agrees.

A `Remix` row of a discography is a release that holds a remix by the artist, and on a master row it can come from one edition only. Other roles close to it (`Producer [Additional Production By]`, `Mixed By`, `DJ Mix`, `Edited By`) are other jobs: list them apart.

## Comparing Titles

The search ignores case, order and punctuation, and needs whole words: `Dead Soul` does not find `Dead Souls`. To compare two titles you have read:

1. **Fold what never tells versions apart**: case, repeated spaces, curly or straight quotes, a final period, `&` and `And`. `Mr Self Destruct` and `Mr. Self Destruct` are one title on two editions.
2. **Set aside a tag that describes the release**, not the recording: `[Bonus Track]`. Keep it in the report.
3. **Keep every version name**: `(Live)`, `(Demo)`, `(Quiet)`, `(V1)`, `(Instrumental)`, `(Radio Edit)`, `Part 2`. `Hurt` and `Hurt (Quiet)` are two entries.
4. **Compare what is left.** Equal titles are candidates for one recording. A longer or shorter title, a translation, or a title found inside another (`Closer`, `Closer To God`) is ambiguous: decide on credits and notes, or leave it unresolved.

A plain title does not promise the original version: some releases leave the version name out, and Discogs asks contributors to drop a store's `(Original Mix)`. When one release holds the same title twice, `Notes:` may say how the two differ.

## Durations

- **Missing** means that nobody entered it. It is not `0:00`, and it neither supports nor rules out a match. `get release @r... -c` prints no total when an untimed track leaves a gap.
- **Measured per release.** Contributors copy the sleeve or time the copy they own, and keep a printed value that is a few seconds off. `Dead Souls` reads 4:50, 4:52 and 4:53 on three releases, which decides nothing.
- **A gap of a minute** suggests an edit or another take. Look for a version name, a credit or a note before you say so.
- **On an index line**, the duration is that of the whole suite, and its parts can be untimed.

## Grouping Appearances

Group rows only under the same artist ref and the same title after the folding above, version name included. Keep one line per release and position:

| Version | Release | Edition | Position | Duration |
|---|---|---|---|---|
| Dead Souls [Bonus Track] | `@r4672193` | 1994 Japan CD | 10 | 4:50 |
| Dead Souls | `@r865067` | 2005 Europe deluxe SACD | 2-5 | 4:53 |

A soundtrack appearance goes in the same table (`Dead Souls`, `@r801435`, position 4, 4:52), with the release artist. Never merge lines into "appears on 3 releases" without the refs, and never replace an edition by its master: another edition may lack the track. Several releases of one master are one album in several editions: count the album once and name the editions you read.

## What Stays Unread

- **A search with rows left, a scan stopped by `--max-requests`, or an edition not read** leaves the claim open for that part. Continue it, or say so.
- **An empty search is about its filters**: that title, that artist name, that format. "On no album" takes the tracklists of the albums you name.
- **Search returns what contributors entered.** A track, credit or release that Discogs lacks looks like one that does not exist: "none found on Discogs", not "none exists".
- **A search can miss a release that matches**, as the apostrophe in SKILL.md shows. For a claim about every appearance, scan the discography too.
- **Budget.** The cost of a survey is mostly 1 request per release read. Choose the editions that can change the answer, pass them to one `tracks` command, and put `--wait` first or cap it with `--max-requests` for more than a minute's allowance.
