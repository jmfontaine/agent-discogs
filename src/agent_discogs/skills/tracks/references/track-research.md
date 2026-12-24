# Track Research

How to read tracklists and credits across releases, and what the answer can claim. The recipes that use these rules are in the Tasks of SKILL.md.

## Contents

- [The Comparison Set](#the-comparison-set)
- [From Master to Tracklist](#from-master-to-tracklist)
- [Reading a Tracklist](#reading-a-tracklist)
- [Songs, Tracks and Appearances](#songs-tracks-and-appearances)
- [Reading Track Credits](#reading-track-credits)
- [Same Name, Another Artist](#same-name-another-artist)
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
- **Heading**: text with no position, duration or parts (`"type": "heading"`), such as `Remixes, B-Sides, Demos And Non Album Tracks`. It describes the tracks below it and is not a track. A heading `-` ends the group.
- **Position**: as the release writes it: `A1`, `7`, `2-5` (disc 2, track 5), `Ba` or `3.2` (parts); `pos` with `--json`. It means something on that release only: quote it with the ref. It does not prove a format: read `Format:` (`get release @r... -c`).
- **Track artist**: `4. <artist> [@a...] - <title>` on a release by several artists. With none, the artist is the release's, in the header.
- **Hidden tracks** can be parts of the last track (`3.3`) or follow silent ones. `(silence)` and `(no audio)` are entries with positions of their own, which `get release @r... -c` counts: leave them out when you compare songs. Between tracks `3` and `99`, `4-98. (no audio)` is a range of 95 tracks; on a set numbered `4-97`, `4-98` it is one track of disc 4.

## Songs, Tracks and Appearances

"How many tracks" has several right answers when a track holds several songs or a release repeats its music. If the units give different numbers and the request does not say which it means, ask. If you cannot ask, give each number with its unit. Always name the unit and the releases counted.

A made-up cassette, side A. Side B lists the same lines as `B1a` to `B3`:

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
| Distinct songs | Each piece once. No headings, no silence, no medley title above its songs | 5 |
| Playable tracks | Each numbered track on each side or disc, silent ones too: the parts `A2.1` to `A2.3` are one | 6 |
| Listed appearances | Each piece every time it is listed, with its position | 10 |

- **`get release @r... -c` gives none of these**: `Tracks: 12 (42:00)` counts each part and each silence, on both sides.
- **Titles only suggest which rows are one song.** A cover is the same song by another artist, and two `Untitled` rows can be two songs. Use credits and notes, and say which pairs stay unresolved.
- **Parts can lack an index line**: `3a`, `3b` in plain rows are still one track. Parts numbered `5`, `6` under an index line are two. When the numbering leaves it open (`Ba`, `Bb`), say so.
- **A suite** is one work, its parts are movements: say which of the two you count.
- **Repeated sides or media**: contributors list the music again for each side, and for each format of a CD and LP set. A set with the same 10 titles on both is 1 release, 10 songs and 20 appearances. Equal titles and durations make the repeat probable, not proven; a note such as "same tracks on both sides" confirms it.
- **Read the notes** for a hidden or unlisted part, or a repeat: `get release @r... -v`, free after `tracks` while it is cached. A medley whose songs nobody listed makes the song count a minimum: say "at least".
- **Count each edition on its own rows.** One can list a hidden part that another leaves out: the entries differ, the audio may not.

## Reading Track Credits

`get credits @r...` prints a line per role. From `@r1156598`: `Vocals: Gordon Haskell [@a...], Jon Anderson [@a...] (Ba)`.

- **A number before the ref is part of the name, the parentheses after the ref are positions.** `Coil [@a...] (2)` is Coil on track 2; `Coil (2) [@a...] (5)` is another artist, named `Coil (2)`, on track 5. With no ref, `Coil (2)` can be either: `get credits @r... --json` keeps `name` and `tracks` apart.
- **Positions** limit the credit to those tracks: `(Ba)`, or a range as Discogs writes it, `(1 to 4, 6)`. Expand the range on that release's own tracklist: tracks 1, 2, 3, 4 and 6.
- **No positions**: the credit covers all tracks, or contributors did not know which ones: Discogs leaves the field empty in both cases. It is evidence about the release. Look for a track in the notes before you put the name on one.
- **Credits on parts are included**, with the position of the part.
- **Brackets qualify the role**: `Remix [Reproduced By]` is a `Remix` credit, and one role can print as several lines. Read every line that starts with the role.
- **A credit is not always printed on the release.** The text in brackets can be a contributor's description, `[Uncredited]` marks a credit from another source, and the notes can say that the sleeve gives names without roles. Read them (`get release @r... -v`) before you say "the sleeve credits".

## Same Name, Another Artist

Discogs gives artists that share a name a number: `Name`, `Name (2)`. A search by name matches words, so its rows can belong to several artists.

1. `search artist "<name>"` lists the candidates. Check one with `get artist @a...` (profile, members, sites).
2. Compare `[@a...]` refs, in the header, before the track titles and on the credit lines. The same ref is the same artist; the same name is not.
3. A person, their aliases and their bands have separate refs. A remix credited to a band's member is not credited to the band: report the name that is on the release.
4. No ref after a name: the credit cannot be tied to an artist. Report the name as unresolved.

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
- **On an index line**, the duration is that of the whole work, and its parts can be untimed. Use it or the sum of the parts, never both: the medley above is 8:00, a side 21:00. With no time on the line and one part untimed, the sum is a minimum.
- **On repeated media**, a total covers every copy: the cassette's 42:00 is the same 21:00 twice. Do not give an untimed LP the durations of the CD in its set.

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
