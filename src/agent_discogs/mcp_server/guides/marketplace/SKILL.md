---
description: Prices, copies for sale, the user's wantlist and a seller's inventory. What each number means, and what nobody can look up.
---

# The Marketplace

This guide assumes `get_guide {"guide": "core"}`.

## Which Tool Answers

- **What is this release worth?** `get_price_suggestions`: Discogs' suggestion for each grade it has one for, and the lowest price asked. It needs credentials that name a user (else `auth_required`), and that user's seller settings on discogs.com (else `seller_settings_required`). Neither error is about the release. Relay the `advice`, and offer `get_market_stats`, which says what sellers ask, not what a copy is worth.
- **Which of these is cheapest, and which do people own or want?** `get_market_stats`.
- **Which pressing of an album is for sale?** `get_versions` with `market`, one request per row.
- **What is on the wantlist, and what of it is for sale?** `get_wantlist`, and with `for_sale` one request per want.
- **What does this seller have?** `get_seller_inventory`, by username.

**An unchecked row is not a "no".** A row whose `market` or `wanted` is null, or that has an `error`, is *unresolved*, not "none for sale" or "not wanted".

<!-- shared: marketplace#What each number means -->

<!-- shared: marketplace#What the API cannot filter or find -->

## Tasks

For recent numbers, add `max_age_seconds` 600.

| ID | Request | Calls |
|---|---|---|
| C4 | A fair price for a VG+ copy | `get_price_suggestions {"refs": ["@r847868"]}`: the `Very Good Plus (VG+)` suggestion, not a sale. When it is left out, there is none: say so |
| C5 | How many copies are for sale, and from what price | `get_market_stats {"refs": ["@r847868"], "currency": "EUR"}` |
| C6 | The cheapest pressing of an album now, here on vinyl | `get_versions {"ref": "@m3719", "format": "Vinyl", "market": true, "currency": "EUR", "limit": 20, "max_requests": 30}`, for any format without `format`. Read every page and every `market_read.next`, then compare `lowest` yourself. Say "the cheapest known" while a row has a null `market`, an `error`, or copies for sale without a `lowest`: it may be cheaper |
| C7 | What it sold for | Not possible: the sales history is on the release's discogs.com page, the `url` in `get_details` |
| C8 | How many people want it against how many have it | `get_market_stats {"refs": ["@r847868"]}`: `want` and `have` in `community`. Rows of `get_versions`, `get_releases` and `search` have them too when Discogs gives them, but not under `added_since`. One that is left out is unknown, not 0 |
| D1 | The wantlist by format, year or label | `get_wantlist {"limit": 100}`, to the end: it has no filter, so keep the matches yourself |
| D2 | Wants for sale from a price or less, here at most EUR 25 | `get_wantlist {"for_sale": true, "max_price": 25, "currency": "EUR", "max_requests": 60}`. Alerts, conditions and countries are not possible |
| D3 | Who sells my wants, and in what condition | Not possible: no endpoint lists a release's sellers. D4 checks one the user names |
| D4 | Which of my wants a seller has | `get_seller_inventory {"username": "<seller>", "in_wantlist": true, "max_requests": 60}`, with `condition` or `ships_from` to narrow |
| D5 | Is this barcode on my wantlist? | `search {"type": "release", "barcode": "765449234620", "release_type": "all", "wanted": true, "limit": 100}`. Report `wanted` for each candidate edition. Other identifiers can match unrelated releases |
| E1 | Suggested prices for my own listings | `get_seller_inventory {"username": "<your username>", "limit": 100}`, then `get_price_suggestions` for the releases. Compare in one currency and for the listing's `condition`. The user changes the prices on discogs.com |
| E2 | My listings with images | The listings as in E1, then `get_details {"refs": ["@r847868"], "include": ["images"]}`: links to the images |
| E3 | The orders I have to ship | Not possible: no tool reads orders |
| E5 | Duplicate listings of mine | The listings as in E1, to the end: two with one `ref` and one `condition` are likely duplicates, and `status` tells one for sale from a draft or a sold one |
| H2 | How prices changed over the years | Not possible: Discogs gives today's numbers only |
