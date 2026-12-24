# Discogs Domain Knowledge

How Discogs structures and categorizes music data. Use this to interpret search results, choose filters, and understand what fields mean. Formats, track positions, unofficial releases, identifiers (rights society hints included) and what makes releases unique are in the pressings skill, condition grading in the marketplace skill.

## Contents

- [Genre and Style](#genre-and-style)
- [Country](#country)
- [Artists](#artists)
- [Titles](#titles)
- [Labels and Catalog Numbers](#labels-and-catalog-numbers)
- [Release Dates](#release-dates)

## Genre and Style

Discogs uses a two-level system: **genre** (broad category) and **style** (sub-genre).

### All 15 genres

Blues; Brass & Military; Children's; Classical; Electronic; Folk, World, & Country; Funk / Soul; Hip-Hop; Jazz; Latin; Non-Music; Pop; Reggae; Rock; Stage & Screen.

A genre name can hold commas: quote it whole, `--genre "Folk, World, & Country"`. Text views separate genres and styles with `;`; `--json` gives arrays.

### Key rules

- Genres can be combined (e.g., Electronic + Rock).
- **Electronic requires at least one style** (e.g., "Drum n Bass", "House", "Techno"). All other genres treat style as optional.
- Style is essentially a sub-genre. The available styles are intentionally limited.

Use `--genre` for broad filtering and `--style` to narrow within a genre.

## Country

Country means the **distribution/sales market**, not the manufacturing location.

- A US label can manufacture in Austria but distribute in Germany. Country = Germany.
- "Worldwide" is used for releases specifically marketed globally (common for digital and post-2010 major label releases).
- For imports, country = where it was imported from (the original market).
- Small labels usually release in the country they are based in.

Rights society codes among a release's identifiers can hint at the country: see Identifiers in the pressings skill.

## Artists

### Primary Artist Name (PAN)

The canonical name on Discogs, printed beside the ref. For performers, this is their stage name. For non-performers (engineers, etc.), it is the name used on the majority of releases.

### Artist Name Variation (ANV)

How a release prints the PAN: a nickname, abbreviation, translation or misspelling. Same ref. "D. Bowie" is an ANV of "David Bowie".

### Aliases

Another name of the same person or group, with its own page and ref. "David Robert Jones" and "David Bowie" are aliases: keep the ref the release credits.

### Disambiguation suffixes

Artists sharing a name are different artists: "John B" and "John B (2)". The number is arbitrary and never swapped. Show the name without it if you like, but keep the ref.

### Groups

A member and the band have separate refs. A credit to one is not a credit to the other.

### Special artists

| Name | When used |
|------|-----------|
| Various | Multiple artists, none billed as main. |
| Unknown Artist | Artist not credited and cannot be determined. |
| No Artist | No artist performing (sound effects, field recordings, etc.). |

### Artist roles on releases

A release has one or more **main artists**, as billed: `Queen [@a...] & David Bowie [@a...]`. Others are billed on a track or in the **credits**. A discography row shows a role:

| Role | Meaning |
|------|---------|
| Main | A main artist, alone or with others. |
| Producer, Remix, DJ Mix | Credited with that job. |
| Mixed by | Studio or DJ mixing: read the release's credits. |
| Appearance | Credited with another job, such as writer. |
| TrackAppearance | The artist of a track. |
| UnofficialRelease | On an unofficial release. |

No search or discography finds every contribution. Which to use for billing, credits or roles, and how far a credit reaches: `agent-discogs skills get tracks`.

## Titles

- **Self-titled**: When a release has no obvious title, the artist's name is used (assumed eponymous). Example: "The Beatles" by The Beatles.
- **Double A-side**: Two featured tracks separated by a slash. Example: "Track A / Track B".
- **Subtitles**: Entered in parentheses when the release lacks its own separator. Example: "Title (Subtitle)".
- **Untitled**: Used when the cover is blank and no external title exists.
- **Singles without a sleeve**: Release title is taken from the A-side track title.

## Labels and Catalog Numbers

### Labels

A label is a brand or imprint used to identify releases. The main label is usually the largest logo on the release. Labels with the same name are disambiguated with numeric suffixes, same as artists.

### Not On Label

Self-released, white labels, unofficial releases (bootlegs, counterfeits, pirates), and other releases with no discernible label use "Not On Label". Common patterns:
- `Not On Label (Artist Name Self-released)` for artist self-releases.
- `Not On Label (Artist Name)` for unofficial releases of that artist's music, of any of the three kinds (see Unofficial Releases in the pressings skill).

### Catalog numbers

The most prominent number on the release (spine, back cover, label). Entered exactly as printed.
- When no catalog number exists, "none" (lowercase) is used.
- Amazon ASINs (B000... prefix) are not catalog numbers. They go in identifiers.
- Label codes (LC-xxxxx) are not catalog numbers. They go in identifiers.

## Release Dates

Three date formats are used:

| Format | Meaning |
|--------|---------|
| YYYY-MM-DD | Exact release date (e.g., 1997-09-02). |
| YYYY-MM-00 | Known year and month, unknown day. |
| YYYY or YYYY-00-00 | Known year only. |

How agent-discogs prints them (unknown parts and a year `0` left out): Dates, in the Output Conventions of SKILL.md.

### Copyright vs release date

Releases carry two copyright symbols:
- **(c)** Copyright: covers packaging, artwork, layout. Usually updated with each release.
- **(p)** Phonographic copyright: covers the sound recording. Usually does not change across reissues.

A CD with "(p) 1985" and "(c) 2003" was likely originally recorded in 1985 and reissued in 2003. Be suspicious of CDs with copyright dates before 1984 (the CD format launched in 1982).
