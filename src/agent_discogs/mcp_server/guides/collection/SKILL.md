---
description: The user's own collection and lists. What they own, how many, twice or at random, what it is worth, and what is on a list.
---

# The User's Collection and Lists

This guide assumes `get_guide {"guide": "core"}`. Every call here but one with `list_id` reads the user's own account, so it needs credentials that name a user, and its answer is personal data: ask for no more than the question needs.

## Which Tool Answers

- **Does the user own these few?** `check_ownership`, with release and master refs in one call.
- **Which rows of a list do they own?** `owned` true on `get_versions` and `get_releases`, at no request. On `search` and `get_seller_inventory` it reads the whole collection.
- **Which copies, in which folder?** `get_collection`, one result per copy.
- **How many, which twice, or a random pick?** `analyze_collection`. Do not page through `get_collection` to count.
- **What is on a list?** `get_lists`, then again with `list_id`. Only the owner can read a private list. An `auth_required` error on a list ID does not prove the credentials are wrong.

**An ownership check that failed is not a "no".** `owned` null and an `error` leave ownership *unresolved* (Reporting Results in `get_guide {"guide": "core"}`). Say "I could not check", not "You don't own it". Only `owned` 0 says so, as of when Discogs was last asked. A number from a call that stopped is sure but may be low (`may_be_low`): say "at least 2 copies".

A filter matches one whole value in any case, so "CD" is not "CDr", and `*` stands for any characters: "Miles*".

## Tasks

| ID | Request | Calls |
|---|---|---|
| A4 | Which pressing of this album do I own, and what is it worth? | `check_ownership {"refs": ["@m3719"]}`, then `get_price_suggestions` for the releases found, once you know the condition of each copy |
| B1 | Which of my records are jazz, on vinyl...? | `get_collection {"genre": "Jazz", "format": "Vinyl", "limit": 100}`. Each release once: `analyze_collection {"view": "distinct", "genre": "Jazz", "format": "Vinyl"}` |
| B2 | How many per label, decade, format...? | `analyze_collection {"view": "counts", "count_by": "decade"}`. A record counts once per value, so the counts can add up to more than the records |
| B3 | Pick a random record | `analyze_collection {"view": "random", "sample_size": 1}`, with a `folder` or a filter if asked |
| B4 | What do I own more than once? | `analyze_collection {"view": "duplicates", "group_by": "release"}` for copies of one pressing, `analyze_collection {"view": "duplicates", "group_by": "master"}` for any pressings of one album |
| B5 | Do I own any pressing of this album? | `search {"type": "master", "query": "The Downward Spiral", "artist": "Nine Inch Nails"}`, then `check_ownership {"refs": ["@m3719"]}` |
| B6 | List my collection with genres, styles and year | `get_collection {"limit": 100}`, to the end |
| B8 | Where is my copy shelved? | `get_collection {"title": "The Downward Spiral", "custom_fields": true}`: the folder, then the user's notes and fields |
| B9 | What did I add recently? | `get_collection {"sort": "added", "descending": true}`. A record added in the last six hours may need `cache` "fresh" |
| B11 | My collection by artist, ignoring "The" | `get_collection {"sort": "artist", "limit": 100}` |
| C1 | What is my collection worth? | `get_collection_value {}`: Discogs' estimate of the whole collection |
| F5 | How many different artists? | `analyze_collection {"view": "counts", "count_by": "artist", "top": 10}`: `groups` in `totals` |

To see which unofficial records by an artist the user owns: `analyze_collection {"view": "distinct", "release_type": "unofficial", "artist_ref": "@a3857"}`. For *bootlegs* these are candidates only: follow Unofficial releases in `get_guide {"guide": "pressings"}` before you give a total.

Adding, moving, rating or removing a record is not possible here: the user does it on discogs.com. A backup or a full export belongs to the command line (What This Server Cannot Do in `get_guide {"guide": "core"}`).

<!-- shared: collection#C2 What is one folder or subset worth? -->

<!-- shared: collection#C3 Which of my records are worth over $50? -->

<!-- shared: collection#D6 Which records of a label's catalogue am I missing? -->

<!-- shared: collection#G4 What should I look for next, from what I own? -->
