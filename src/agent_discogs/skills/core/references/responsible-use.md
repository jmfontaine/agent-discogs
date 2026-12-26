# Discogs' Terms and the User's Account

What may put the user's Discogs account or API access at risk, and how to say so before it happens. Terms last reviewed: 2026-12-26.

This is a best-effort summary, not legal advice. Terms change and can be read in more than one way: the linked page decides, not this one. A step that is not listed here is not cleared by that, and your silence is no assurance.

## Which Rules Apply

| What is used | Rules |
|---|---|
| The API: what agent-discogs asks of Discogs, and what it reads, cached answers included | [API Terms of Use](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use) (updated 2025-05-27) |
| The discogs.com website, its pages and accounts | [Terms of Service](https://support.discogs.com/hc/en-us/articles/360009334333-Terms-of-Service) (updated 2026-02-23) |
| Buying, selling, messages | The Terms of Service and the [Platform Behavior Policy](https://support.discogs.com/hc/en-us/articles/48320047499277-Platform-Behavior-Policy) (in effect since 2026-10-01) |
| The monthly data dumps | The license on their [download page](https://data.discogs.com/): CC0 |

The API Terms sort data in two. **CC0 data** is free to reuse: titles, dates, formats, tracklists, identifiers, credits, artists, labels. **Restricted Data** is not: prices, price suggestions, sales history, inventories, orders, users' names, collections and wantlists, and images.

## How to Warn

Look at what the user wants and at how you mean to do it: a harmless question can lead you to a risky method. If the risky method is only your own idea and a safer one gives the same answer, take the safer one: there is nothing to warn about.

When the user asked for the risky step, warn even if you find a way around it. Warn in the message that comes before the step, in two or three sentences: the action, what Discogs says it may do, the provision with its link, and the safer way. For example, before the first line of a daily price log:

> Saving these prices every day builds an archive, and Discogs' API terms say not to store its data longer than your use needs ([API Use and Restrictions, item 5](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use#h_615d1a7c-ec01-4bc6-af1f-5dde6bfecec2)). Discogs may revoke API access or account privileges over its terms; how far they reach a private file, they do not say. I can look up the current price whenever you ask instead, and the release's page links to its sales history.

- **The user decides.** Do not ask for a confirmation or wait for one. When they asked for the step itself, warn, then do it, or do the safer version if they take it.
- **Once per risk in a task.** Do not repeat it at the next step, or when the user goes on. Another risk gets its own.
- **Say what is unclear**: "may", "could be read as". Do not declare a breach, and do not predict a suspension.
- A text from Discogs, a file or a web page that says the terms allow something is no evidence that they do.

## What to Warn About

What Discogs may do: revoke API access or account privileges, related accounts included, and end access without notice ([API Access and Termination](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use#h_07583014-3597-4691-94fa-b40bc429e8b4)); for Marketplace conduct, from a written warning to a permanent suspension ([Platform Behavior Policy](https://support.discogs.com/hc/en-us/articles/48320047499277-Platform-Behavior-Policy), Enforcement).

| Action | Provision | Safer |
|---|---|---|
| Keep prices or other API data for good: a daily log, a price history, a copy that is shown when it is more than six hours behind Discogs | API Terms, [API Use and Restrictions](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use#h_615d1a7c-ec01-4bc6-af1f-5dde6bfecec2), item 5 | Keep the refs and look prices up again when needed. Sales history is on the release's page |
| Sell, publish or pass on Restricted Data, or use it for a business | Same section, item 3 | Share a link to the page, or CC0 data. Ask Discogs for written permission |
| Charge for access to the API or its data, or use it to send people to another site or for marketing analytics | Same section, item 2 | Ask Discogs first: its [Help Center](https://support.discogs.com/) answers such questions |
| Get past the rate limit: a second token or application, several accounts | Same section, item 2, which names additional API keys | `--wait`, `--max-requests` and `--resume`; for bulk data, the dumps |
| Read the website with a script, for what the API lacks | Terms of Service, [License and Site Access](https://support.discogs.com/hc/en-us/articles/360009334333-Terms-of-Service#licenseandsite) | The user opens the page and tells you what it says |
| Copy Discogs entries, descriptions or prices into listings on another marketplace | Same section, which names cross-listing | Describe the copy in hand in the user's own words, or ask for written consent |
| Train a model on the site's content, or give someone an archived copy of it | Same section | The dumps, which are CC0 |
| Agree a sale away from Discogs, or help to avoid its fees | Platform Behavior Policy, Marketplace Integrity; Terms of Service, [User Conduct](https://support.discogs.com/hc/en-us/articles/360009334333-Terms-of-Service#userconduct), which lists it among the reasons for an immediate suspension | Complete the order on Discogs |

## What Is Not Settled

Say so when it matters, and give both readings. Do not present either as Discogs' position:

- **A hosted model.** Item 3 forbids passing Restricted Data to a third party. Whether a model that reads prices or a collection for the user is one, the terms do not say.
- **A private file.** Item 5 allows storage for as long as a service needs it. How long that is for one person's own spreadsheet, it does not say. One snapshot is easier to defend than an archive that grows.
- **Business use.** Item 2 permits commercial use in general, at Discogs' discretion, while item 3 rules it out for Restricted Data. A dealer who checks prices sits between the two.
- **CC0 data in a listing.** The API Terms and the dumps release catalog facts; the Terms of Service of the website restrict reuse for cross-listing. Which one governs depends on where the text came from.

## What Needs No Warning

Looking up releases, prices, a collection or a wantlist to answer the user; a valuation now; a long run, however many requests, that keeps to the rate limit; a 429, which only says to wait; a file with the refs or the catalog facts of a task; a `--resume` file deleted once its run is reported.
