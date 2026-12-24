---
name: tracks
description: Track research across Discogs releases. Load it when a task asks which releases carry a track, which tracks are on no album, what bonus tracks an edition adds, which compilations or soundtracks an artist appears on, what two artists recorded together, which other versions of a track exist, who remixed whom, or whether a credit names the right artist and track. It is a guide, not the `tracks` command, which prints one release's tracklist.
allowed-tools: Bash(agent-discogs:*)
---

# agent-discogs: tracks

This skill assumes you have read `agent-discogs skills get core` (setup, refs, budget, errors).

Two things share the name: `agent-discogs skills get tracks` prints this guide, and `agent-discogs tracks @r...` is the command that prints the tracklist of a release.

## Before you search

Discogs has no track entity: a track is a line in the tracklist of each release that carries it, with no ID that links the lines. A search finds candidate releases; their tracklists and credits give the answer.

1. **Fix the artist.** Take the `[@a...]` ref, not the name: `Coil` and `Icon Of Coil` both answer `search artist "Coil"`, and `Name (2)` is someone else than `Name`. An alias or a band has its own ref too. See [Artist Identity](references/track-research.md#artist-identity).
2. **Name what you compare with** before you say "non-album", "bonus" or "exclusive": which albums, which editions, official releases only or not. See [The Comparison Set](references/track-research.md#the-comparison-set).
3. **Find candidates**: `search master` for one row per album or single, `search release` for each edition and for releases with no master.
4. **Read the release**, not only its master: `tracks @r...` for positions, version names and parts, `get credits @r...` for roles. Both read the same response, so the second is free. See [From Master to Tracklist](references/track-research.md#from-master-to-tracklist).
5. **Report each appearance** with its release ref, position, full title and the credit that decides, and say what you did not read.

## Which search matches which artist

| To find | Pass | Misses |
|---|---|---|
| Releases billed to the artist, alone or with others (`Queen & David Bowie`) | `--artist "<name>"` | Releases that name the artist only on a track or a credit, such as a soundtrack by `Various` |
| Releases that name the artist on a track or in the credits | `--credit "<name>"` | Releases with the artist in the header only |
| Discography rows whose role contains a word | `get releases @a... --role <word>` | Unlinked credits, jobs with no role of their own (writers and engineers show as `Appearance`), and which track it is: open the release |
| Who did what on one release, and on which tracks | `get credits @r...`, then `tracks @r...` | Credits nobody entered, and the tracks of a credit with no positions |

The first two match names, not refs: a namesake can answer, and an alias can be missed (`--artist "David Bowie" --year 1965` finds nothing, though a single of that year is by his alias David Robert Jones). Open the release before you attribute a role or a track to someone.

`--track` matches whole words in track titles, parts of a suite included, whatever their order, case or punctuation. An apostrophe can lose matches: `"I'm Afraid Of Americans"` missed releases that `"Afraid Of Americans"` found. Retry without the word that holds it before you report no result.

## What a match proves

- **The same title is not the same recording.** Live takes, edits and re-recordings often share one.
- **A close duration is not the same recording either**, and a different one does not prove another: contributors time each release apart. A missing duration is unknown, not zero.
- **An absent credit is unknown**, not a no. Read `Notes:` (`get release @r... -v`) before you say that nobody is credited.
- **A credit with no positions names no track.** It does not show that the person is on a given one. [Reading Track Credits](references/track-research.md#reading-track-credits) tells the kinds of credit apart, and [Settling a Doubtful Credit](references/track-research.md#settling-a-doubtful-credit) says when to look further and when to stop.

Discogs holds no audio and no fingerprint. Call two appearances the same recording only when a release says so, and *probable* or *unresolved* otherwise (Reporting Results in `agent-discogs skills get core`). [Comparing Titles](references/track-research.md#comparing-titles) and [Durations](references/track-research.md#durations) have the rules.

## Tasks

Recipes for requests about tracks, by stable ID. The legend and the other skills' tasks are under Tasks in `agent-discogs skills get core`.

### G2 Which releases contain this track?

Status: works

```bash
agent-discogs search release --track "Hurt" --artist "Nine Inch Nails" --release-type all --limit 100
```

Matches track titles only, longer ones included (`Hurt (Quiet)`): `tracks @r...` shows which one a release has. Without `--artist` a common title matches thousands of releases; `search master --track ...` gives one row per album. For releases by other artists, see G7.

Cost: 1 per page.

### G5 Which tracks by this artist are on no album?

Status: works, costly

List the albums (the comparison set), then the singles, EPs and compilations, one `--format` at a time. Read a candidate's tracklist, look for each of its tracks on a release tagged Album, and read the album and the editions found:

```bash
agent-discogs search master --artist "Nine Inch Nails" --format Album --limit 100
agent-discogs search master --artist "Nine Inch Nails" --format Maxi-Single --limit 100
agent-discogs get master @m52597
agent-discogs search release --track "Memorabilia" --artist "Nine Inch Nails" --format Album --limit 100
agent-discogs get master @m3719
agent-discogs tracks @r865067
```

A finished search with no matching title says "no match under these filters", no more: try the title's other spellings, then read the editions of the albums you name in the claim. A match is often one edition: `Memorabilia` is track 5 of the single (`@m52597`), absent from the 1994 album (`@m3719`, main release `@r847868`) and 2-9 on its 2005 deluxe edition (`@r865067`). The search also returns a 2026 album with that title in its tracklist. Report "not on the original album; on its deluxe edition, and as a title on a later album", never "non-album" alone. Tracks released only on compilations need G7 too.

Cost: 1 per 100 rows of each search + 1 per master or release read; at least 1 search per candidate track.

Would need: a track index with the releases of each track (Discogs API limit).

### G6 Which bonus tracks does this edition add?

Status: works, costly

Choose the baseline edition and name it: the master shows the tracklist of its `Main release:`, or read another edition. List the editions in question and compare the tracklists by title. Then search the extra title for every edition that carries it:

```bash
agent-discogs get master @m3719
agent-discogs get versions @m3719 --country Japan --limit 100
agent-discogs tracks @r4672193
agent-discogs search release --track "Dead Souls" --artist "Nine Inch Nails" --title "The Downward Spiral" --release-type all --limit 100
```

Against the 1994 US CD (`@r847868`), `@r4672193` adds `10. Dead Souls [Bonus Track]`. It sits mid-album and moves every later track down by one, so compare titles, not positions. Versions rows carry no tracklist: an edition you did not read is unknown.

Cost: 1 (the master) + 1 per page of its versions + 1 per edition read + 1 per page of the search.

Would need: track counts or tracklists on version rows (Discogs API limit).

### G7 Which compilations and soundtracks does this artist appear on?

Status: works, costly

For one track, search it with the artist as a credit. For every appearance, scan the discography, then read the release:

```bash
agent-discogs search release --track "Dead Souls" --credit "Nine Inch Nails" --limit 100
agent-discogs get releases @a3857 --role Appearance --limit 100 --max-requests 60
agent-discogs tracks @r801435
```

`--role Appearance` keeps the roles `Appearance` and `TrackAppearance`. The tracklist names the artist of each track: `4. Nine Inch Nails [@a3857] - Dead Souls (4:52)`. A track by someone else that only covers or samples the artist can be listed too: the ref before the title decides. The artist's own compilations are under `--artist "<name>" --format Compilation`.

Cost: 1 per 100 rows of the search; 1 (the name; none with `--json`) + 1 per 100 discography rows scanned; 1 per release read.

Would need: the track on discography rows (Discogs API limit).

### G8 Which tracks did these two artists make together?

Status: works, costly

Search the releases of one that credit the other, then read the role and the positions. Repeat the search with the names swapped:

```bash
agent-discogs search release --artist "King Crimson" --credit "Jon Anderson" --limit 100
agent-discogs get credits @r1156598
agent-discogs tracks @r1156598
```

`Vocals: ..., Jon Anderson [@a...] (Ba)` is a guest on position `Ba` alone, which the tracklist shows as a part of a suite. With no positions after a name, the credit is for the whole release or for tracks nobody specified: do not pin it on one. A shared main credit (`A & B`, `A Featuring B`) is in the release's header or before the track title instead. One release with both names is no collaboration if their credits are on different tracks.

Cost: 1 per 100 rows of each search + 1 per release read; `tracks` after `get credits` is free.

Would need: a search on two credits of one track (Discogs API limit).

### G9 Which other versions of this track exist?

Status: works, costly

List the masters that carry the title, read the tracklists of the candidates, list the editions of one, and read each edition that matters:

```bash
agent-discogs search master --track "Hurt" --artist "Nine Inch Nails" --limit 100
agent-discogs get master @m3719 @m3755
agent-discogs get versions @m3719 --year 2005 --limit 100
agent-discogs tracks @r865067
```

`get master` shows the tracklist of one edition, its `Main release:`: `Hurt` is track 14 of the first, `Hurt (Quiet)` track 5 of the second. Another edition of the first, `@r865067`, holds both, at 1-14 and 2-6: four rows, two version names. Keep each one ([Grouping Appearances](references/track-research.md#grouping-appearances)). Add `--release-type all` for bootleg live takes, and run G2 for releases with no master.

Cost: 1 per 100 rows of the search + 1 per master read + 1 per page of its versions + 1 per release read.

Would need: recordings linked across releases (Discogs API limit).

### G10 Which tracks did this artist remix?

Status: works, costly

The artist is the remixer: scan the discography for the role, open an edition of each master, and read the credit:

```bash
agent-discogs get releases @a3857 --role Remix --limit 100 --max-requests 60
agent-discogs get versions @m53966 --limit 100
agent-discogs get credits @r97226
agent-discogs tracks @r97226
```

`Remix [Reproduced By]: Nine Inch Nails [@a3857] (1 to 4, 6)`: the name on the `Remix` line made the remix. The release artist (the track artist on a compilation) is the one remixed: David Bowie here. Track 5 is by another remixer. The credit can be missing from some editions of a master: read another before you drop the row.

Cost: 1 (the name; none with `--json`) + 1 per 100 discography rows scanned + 2 per master + 1 per release read; `tracks` after `get credits` is free.

Would need: the track on discography rows (Discogs API limit).

### G11 Who remixed this artist's tracks?

Status: works, costly

The artist is the one remixed: `--role Remix` answers G10, not this. Search the track on the artist's own singles, then read the notes, the tracklist and who has a `Remix` credit, in one response:

```bash
agent-discogs search release --track "Closer" --artist "Nine Inch Nails" --format Maxi-Single --limit 100
agent-discogs get release @r4403 -v
```

`Remix: ..., Coil [@a...] (2), Danny Hyde [@a...] (2)` with `2. Closer (Precursor)` means that Discogs credits both with the remix of track 2: name both. The notes add that the sleeve names the remixers without exact roles, so say that too. With a remixer in mind, add `--credit "Coil"` to the search. Repeat with `--format Album` and `Single`, and with `--credit "Nine Inch Nails"` in place of `--artist` for remixes issued on other people's releases. An artist can also remix their own track: compare the refs.

Cost: 1 per 100 rows of each search + 1 per release read.

Would need: a search by role (Discogs API limit).
