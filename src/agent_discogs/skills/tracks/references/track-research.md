# Track Research

How to read tracklists and credits across releases, and what the answer can claim. The recipes that use these rules are in the Tasks of SKILL.md.

## Contents

- [The Comparison Set](#the-comparison-set)
- [From Master to Tracklist](#from-master-to-tracklist)
- [Reading a Tracklist](#reading-a-tracklist)
- [Songs, Tracks and Appearances](#songs-tracks-and-appearances)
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

- **The Album tag is broad**: remix albums, live albums and deluxe sets have it too. Say which rows you drop.
- **A deluxe edition can hold the B-sides**: non-album against the original edition, album tracks against the deluxe one. State both.
- **Official or not.** `search` drops unofficial releases by default, `get versions` keeps them. Say which the claim covers.
- **Bonus is a word on the release** (`[Bonus Track]` in a title, a heading `Bonus Tracks`), **or your comparison** (an extra title against the baseline). It may be in `Notes:` only (`get release @r... -v`).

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

- **Index line** (`Lizard`): the whole work, often with no position. With `--json` it has `"type": "index"` and its parts are in `sub_tracks`: walk them too.
- **Heading**: text with no position, duration or parts (`"type": "heading"`), such as `Remixes, B-Sides, Demos And Non Album Tracks`. It describes the tracks below and is not one. A heading `-` ends the group.
- **Position**: as the release writes it: `A1`, `7`, `2-5` (disc 2, track 5), `Ba` or `3.2` (parts); `pos` with `--json`. It means something on that release only: quote it with the ref. It does not prove the format: read `Format:` in `get release`.
- **Track artist**: `4. <artist> [@a...] - <title>` on a release by several artists. With none, the artist is the release's, in the header.
- **Hidden tracks** can be parts of the last track (`3.3`) or follow silent ones: between `3` and `99`, `4-98` is 95 tracks. `(silence)` and `(no audio)` are rows, not songs.

## Songs, Tracks and Appearances

When these units give different numbers and the request does not say which it means, ask. If you cannot, give each. Always name the unit and the releases counted. Count from `tracks @r... --json`.

A made-up cassette, side A (side B repeats it as `B1a` to `B3`):

```
  Recorded In Concert
  Medley (8:00)
    A1a. Song One
    A1b. Song Two
  A2.1. Song Three (4:00)
  A2.2. (silence) (1:00)
  A2.3. Song Four (3:00)
  A3. Song Five (5:00)
```

| Unit | Count | Cassette |
|---|---|---|
| Distinct songs | Each piece once; no heading, silence or medley title above its songs | 5 |
| Playable tracks | Each numbered track per side or disc, silent ones too: `A2.1` to `A2.3` are one | 6 |
| Listed appearances | Each piece, each listing | 10 |

- **`get release @r... -c` gives none**: `Tracks: 12 (42:00)` counts every part and silence.
- **Titles only suggest which rows are one song**: a cover is the same song, two `Untitled` rows may not be. Report what stays unresolved.
- **Parts** `3a`, `3b` are one track, with or without an index line; parts `5`, `6` are two. `Ba`, `Bb` can be either: say so.
- **A suite** is one work, its parts movements: say which you count.
- **Repeated sides or media** are listed each time: a CD and LP set with the same 10 songs is 1 release, 10 songs, 20 appearances. Equal titles and durations make a repeat probable; a note ("same tracks on both sides") confirms it.
- **Notes** (`get release @r... -v`) can name a hidden part or a repeat. Unlisted medley songs make the song count a minimum.
- **Count each edition on its own rows**: a part one omits may still play.

## Reading Track Credits

`get credits @r...` prints a line per role. From `@r1156598`: `Vocals: Gordon Haskell [@a...], Jon Anderson [@a...] (Ba)`.

- **A number before the ref is part of the name, the parentheses after the ref are positions.** `Coil [@a...] (2)` is Coil on track 2; `Coil (2) [@a...] (5)` is another artist, named `Coil (2)`, on track 5. With no ref, `Coil (2)` can be either: `get credits @r... --json` keeps `name` and `tracks` apart.
- **Positions** limit the credit to those tracks: `(Ba)`, or a range as Discogs writes it, `(1 to 4, 6)`. Expand it on that release's own tracklist.
- **Brackets qualify the role**: `Remix [Reproduced By]` is a `Remix` credit. Read every line that starts with the role.

| Credit | Looks like | Supports |
|---|---|---|
| Track-specific | `Jon Anderson [@a...] (Ba)` | This artist, role and track |
| No positions | `Gordon Haskell [@a...]` | The role on the release, on all tracks or unknown ones. It proves no given track |
| Unlinked | `Written By: Lennon-McCartney (A1)` | The name as text, tied to no artist or discography. `Written By`, `Artwork By`, `Photography`, `Executive Producer` and `Other` never link; `Written-By`, with a hyphen, does |
| Uncredited | `Vocals [Uncredited]: ...` | An outside source, not the release: say so |
| Missing | No line | Nothing: nobody entered it |

- **A release credit with no positions hides those of its track credits**, for the same artist and role. `get credits @r... --json --full` keeps them, under `track_credits`, and any ANV, in `name_variation`.
- **Read `Notes:`** (`get release @r... -v`) before you say "the sleeve credits": a sleeve can name people without roles.

## Artist Identity

Compare `[@a...]` refs, never names:

| Relation | Refs | Example |
|---|---|---|
| Name variation | One | `D. Bowie` for David Bowie |
| Alias | Two, one person or group | David Robert Jones and David Bowie |
| Namesake | Two, different artists | `Coil` and `Coil (2)` |
| Membership | The person's and the band's | Robert Fripp and King Crimson |

```bash
agent-discogs search artist --anv "David Robert Jones"   # finds both aliases
agent-discogs get artist @a10263                         # profile, sites, members
agent-discogs get artist @a10263 --json --full           # only for its links: aliases, groups
```

- **Report the ref the release credits**, even when you drop a `(2)` from the name. A 1965 single that prints "Davy Jones" credits David Robert Jones [@a1240431]: add "an alias of David Bowie", but keep that ref.
- **A missing link proves nothing**: `--json --full` holds only the links contributors made.
- **Never carry a credit over** to another release or edition, or between a member and the band.

## Settling a Doubtful Credit

| In doubt | Can settle it | Leave it open when |
|---|---|---|
| Whether two refs are one person | A link or profile in the artist details | Only names agree |
| Who an unlinked name is | A linked credit for the same job and track, or a full name in the booklet | Several artists fit |
| Which tracks a credit covers, or whether someone missing took part | `Notes:`, then the booklet of that edition | There is no booklet or, for a track, it names none |

Ask the user to read the booklet, on their copy or in a scan (`get release @r... --json --include images`). Otherwise call it *unresolved* and name what would decide.

## Both Directions of a Remix

| Question | The artist is | Start | The answer is |
|---|---|---|---|
| What did X remix? (G10) | The remixer | `get releases @a... --role Remix` | Tracks where X is on the `Remix` line; their artist is someone else, or X |
| Who remixed X? (G11) | The one remixed | `search release --artist "X" --track "<title>"` | The other names on the `Remix` line, with their positions |

Read three things on the release: the `Remix` line (who), its positions (which tracks), and the artist of those tracks (whose recording). A version name such as `(Precursor)` says that a track is another version, not who made it, and a name in a title (`(X Remix)`) is a lead until the credit agrees.

A `Remix` row of a discography is a release that holds a remix by the artist, and on a master row it can come from one edition only. Other roles close to it (`Producer [Additional Production By]`, `Mixed By`, `DJ Mix`, `Edited By`) are other jobs: list them apart.

## Comparing Titles

The search ignores case, order and punctuation, and needs whole words: `Dead Soul` does not find `Dead Souls`. To compare two titles:

1. **Fold what never tells versions apart**: case, repeated spaces, curly or straight quotes, a final period, `&` and `And`. `Mr Self Destruct` and `Mr. Self Destruct` are one title.
2. **Set aside a tag that describes the release**, not the recording: `[Bonus Track]`. Still report it.
3. **Keep every version name**: `(Live)`, `(Demo)`, `(Instrumental)`, `(Radio Edit)`, `Part 2`. `Hurt` and `Hurt (Quiet)` are two entries.
4. **Compare what is left.** Equal titles are candidates for one recording. A translation, or a title found inside another (`Closer`, `Closer To God`), is ambiguous: decide on credits and notes, or leave it unresolved.

A plain title does not promise the original version: some releases omit version names. When one release holds a title twice, `Notes:` may say how they differ.

## Durations

- **Missing** neither supports nor rules out a match. `get release @r... -c` prints no total when an untimed track leaves a gap.
- **Measured per release**, from the sleeve or a copy. `Dead Souls` reads 4:50, 4:52 and 4:53 on three releases, which decides nothing.
- **A gap of a minute** suggests an edit or another take: look for a version name, credit or note.
- **An index line's duration** covers the whole work. Use it or the sum of its parts, never both: the medley above is 8:00, a side 21:00. If the line and a part are untimed, the sum is a minimum.
- **On repeated media**, a total covers every copy: 42:00 above is 21:00 twice. Never time an untimed LP from its set's CD.

## Grouping Appearances

Group rows only under one artist ref and one folded title, version name included, with a line per release and position:

| Version | Release | Edition | Position | Duration |
|---|---|---|---|---|
| Dead Souls [Bonus Track] | `@r4672193` | 1994 Japan CD | 10 | 4:50 |
| Dead Souls | `@r865067` | 2005 Europe deluxe SACD | 2-5 | 4:53 |

A soundtrack appearance goes there too (`Dead Souls`, `@r801435`, position 4, 4:52), with the release artist. Never write "appears on 3 releases" without the refs, or replace an edition by its master: another edition may lack the track. Releases of one master are one album: count it once and name the editions read.

## What Stays Unread

- **A search with rows left, a scan stopped by `--max-requests`, or an edition not read** leaves the claim open for that part. Continue it, or say so.
- **An empty search is about its filters**: that title, that artist name, that format. "On no album" takes the tracklists of the albums you name.
- **Search returns what contributors entered.** A track, credit or release that Discogs lacks looks like one that does not exist: "none found on Discogs", not "none exists".
- **A search can miss a release that matches**, as the apostrophe in SKILL.md shows. For a claim about every appearance, scan the discography too.
- **Budget.** The cost of a survey is mostly 1 request per release read. Choose the editions that can change the answer, pass them to one `tracks` command, and put `--wait` first or cap it with `--max-requests` for more than a minute's allowance.
