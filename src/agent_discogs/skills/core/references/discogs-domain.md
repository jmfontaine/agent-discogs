# Discogs Domain Knowledge

Formats, track positions, unofficial releases, identifiers and what makes releases unique are in the pressings skill, condition grading in the marketplace skill.

## Contents

- [Checking a Source](#checking-a-source): notes, ratings, conflicts
- [Genre and Style](#genre-and-style)
- [Country](#country)
- [Artists](#artists)
- [Titles](#titles)
- [Labels and Catalog Numbers](#labels-and-catalog-numbers)
- [Release Dates](#release-dates)

## Checking a Source

For a claim no Discogs field settles, such as who a code or a name belongs to:

| Source | Supports |
|---|---|
| Official: the [Database Guidelines](https://support.discogs.com/hc/en-us/articles/360004016474-Overview-of-Submission-Guidelines-for-Releases), or the body that assigns the code | How Discogs wants data entered; what the code means. Nothing outside that scope |
| Community: a profile, list, wiki or post, even one Discogs links to | A lead to check |
| One observation: a copy, a photo, a note | That item |

- **Name the source**: author or maintainer if known, the entry, its date or last update, its scope.
- **Check a lead against independent evidence.** Pages that repeat one claim are one source.
- **Sources disagree**: give both and what stays open. Newer alone proves nothing; recheck an old one.
- **A link is dead or unopened**: qualify the claim or drop it. A link in Discogs data still needs the user's word.
- **A list that changes**, such as codes by plant: read it again each time, never from memory.

### What an entry proves

Say which it is: a claim the entry **records**, what the collector **observes** on a copy, or what you **infer**.

- **Release notes** (`Notes:`) are facts contributors wrote about the release ([§11](https://support.discogs.com/hc/en-us/articles/360005055333-Database-Guidelines-11-Release-Notes)). Why the entry changed is in its edit history and submission notes, which agent-discogs cannot read: never say you checked them.
- **Ratings** (`4.43/5 (602 votes)`, JSON `community.votes`) come from users who like the release or not. Data-quality votes, not shown here, judge the submission ([§20](https://support.discogs.com/hc/en-us/articles/360005055593-Database-Guidelines-20-Voting-Guidelines)). However many, neither authenticates a copy.
- **Images** must be of the exact release ([§13](https://support.discogs.com/hc/en-us/articles/360005006874-Database-Guidelines-13-Images)); one can be wrong. Do not open them: ask the collector to compare.

**On a conflict**, name both sides, leave open what depends on it, and ask for the mark that decides: a runout, the spine, a photo of disc and sleeve. It can settle which release a copy is while the entry stays disputed. If the entry's past matters, ask the collector to click **Edit Release** on its page, read the history and notes ([§14](https://support.discogs.com/hc/en-us/articles/360005055413-Database-Guidelines-14-Updating-Information)) and change nothing.

## Genre and Style

A **genre** is a broad category, a **style** a sub-genre. The 15 genres:

Blues; Brass & Military; Children's; Classical; Electronic; Folk, World, & Country; Funk / Soul; Hip-Hop; Jazz; Latin; Non-Music; Pop; Reggae; Rock; Stage & Screen.

A genre name can hold commas: quote it whole, `--genre "Folk, World, & Country"`. Text views separate genres and styles with `;`; `--json` gives arrays.

Genres can be combined. Only **Electronic requires a style** (e.g., "House", "Techno").

## Country

Country means the **distribution/sales market**, not the manufacturing location.

- Made in Austria for a US label and sold in Germany: Germany.
- "Worldwide" is a release marketed globally, as many digital ones.
- An import keeps its original market.

Rights society codes among a release's identifiers can hint at the country: see Identifiers in the pressings skill.

## Artists

### Primary Artist Name (PAN)

The canonical name on Discogs, printed beside the ref: a performer's stage name, or the name most releases use for others (engineers, etc.).

### Artist Name Variation (ANV)

How a release prints the PAN: a nickname, abbreviation, translation or misspelling. Same ref. "D. Bowie" is an ANV of "David Bowie".

### Aliases

Another name of the same person or group, with its own page and ref. "David Robert Jones" and "David Bowie" are aliases: keep the ref the release credits.

### Disambiguation suffixes

Artists sharing a name are different artists: "John B" and "John B (2)". The number is arbitrary and never swapped. Show the name without it if you like, but keep the ref.

### Groups

A member and the band have separate refs. A credit to one is not a credit to the other.

### Special artists

Various: several, none billed as main. Unknown Artist: not credited, nor found. No Artist: nobody performs.

### Artist roles on releases

A release has one or more **main artists**, as billed: `Queen [@a...] & David Bowie [@a...]`. Others are billed on a track or in the **credits**. A discography row shows a role:

| Role | Meaning |
|------|---------|
| Main | A main artist. |
| Producer, Remix, DJ Mix | Credited with that job. |
| Mixed by | Studio or DJ mix: read the credits. |
| Appearance | Credited with another job, such as writer. |
| TrackAppearance | The artist of a track. |
| UnofficialRelease | On an unofficial release. |

No search or discography finds every contribution. Which to use, and how far a credit reaches: `agent-discogs skills get tracks`.

## Titles

- **Self-titled**: with no obvious title, the artist's name: "The Beatles".
- **Double A-side**: "Track A / Track B". **Subtitle**: "Title (Subtitle)", unless the release prints its own separator.
- **Untitled**: the cover is blank and nothing else gives a title. **Single, no sleeve**: the A-side's title.

## Labels and Catalog Numbers

A label is a brand or imprint, usually the largest logo on the release. Labels sharing a name get suffixes, as artists do.

### Not On Label

A release with no discernible label: self-released, white label, unofficial or other. Common patterns: `Not On Label (Artist Name Self-released)`, and `Not On Label (Artist Name)` for unofficial releases of that artist's music, of any kind (see Unofficial Releases in the pressings skill).

### Catalog numbers

The most prominent number on the release, as printed, or "none". Amazon ASINs (B000...) and label codes (LC ...) are identifiers, not catalog numbers.

## Release Dates

Discogs lists a day (1997-09-02), a month (`1997-09-00`) or a year only. How agent-discogs prints them (unknown parts and a year `0` left out): Dates, in the Output Conventions of SKILL.md.

### Which date is it?

- **`Released:`** dates this edition in its market, as Discogs lists it. It can be missing or a guess.
- **℗** is the copyright of the sound recording. Reissues usually keep it.
- **©** is that of the release: media, packaging, artwork. Often updated, not always.
- **A recording date** is that of a session or concert, in the notes or credits.

"℗ 1985" and "© 2003" on a CD date copyrights. Neither proves when it was recorded or when this CD came out ([§8.1](https://support.discogs.com/hc/en-us/articles/360005055093-Database-Guidelines-8-Release-Date)). A CD copyright before 1984 is suspect.

Quote a printed date as it is, no more precise. If no words say what it dates, ask for the text around it or a photo: Dates on the Packaging, pressings `--ref discogs-domain`.
