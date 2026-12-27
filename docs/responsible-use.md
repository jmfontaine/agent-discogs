# Discogs' terms and your account

agent-discogs only reads Discogs, with your own credentials. What you or your agent do with what it reads is under Discogs' terms, and breaking them can cost you API access or the account. The bundled guides tell agents to warn you before a step that carries such a risk. This page says what to expect from these warnings, and what to look out for when you use the CLI yourself.

Discogs' terms were last reviewed for this page and for the guides on 2026-12-26.

## What a warning looks like

Before the step, the agent names the action and what it could cost, links the provision and suggests a safer way when there is one. It warns once per risk in a task. The decision is yours: the agent asks for no confirmation, and no agent-discogs command is blocked, prompts you or prints a warning about terms.

It weighs your goal and its own method. Asking for the credits of 500 releases is ordinary research. A second token to get them faster is not.

## What the warnings cannot do

They are best effort. An agent can miss a risk or warn about something harmless. Discogs can change its terms at any time, and some of them can be read in more than one way: a good warning says so instead of calling a step a breach. **No warning does not mean that a step complies.** The official pages decide:

- [API Terms of Use](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use), for what agent-discogs reads from Discogs;
- [Terms of Service](https://support.discogs.com/hc/en-us/articles/360009334333-Terms-of-Service), for the website and your account;
- [Platform Behavior Policy](https://support.discogs.com/hc/en-us/articles/48320047499277-Platform-Behavior-Policy), for buying, selling and dealing with other users.

When it matters, ask Discogs through its [Help Center](https://support.discogs.com/).

## What to look out for

| Think twice before you | Why | Instead |
|---|---|---|
| keep a permanent archive of prices or other API data | The API terms limit how long you may store it ([API Use and Restrictions](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use#h_615d1a7c-ec01-4bc6-af1f-5dde6bfecec2), item 5) | Look the price up when you need it. Each release's page on discogs.com links to its sales history |
| sell, publish or pass on prices, inventories, collections or images, or use them for a business | They are Restricted Data (item 3). Titles, tracklists, credits and labels are not | Share a link to the page |
| use a second token, application or account to get past the rate limit | The API terms name extra API keys as an example of what is forbidden (item 2) | `--wait`, `--max-requests` and `--resume` ([Caching and request budget](caching-and-budget.md)) |
| copy Discogs entries or prices into listings on another marketplace | The Terms of Service name cross-listing under [License and Site Access](https://support.discogs.com/hc/en-us/articles/360009334333-Terms-of-Service#licenseandsite) | Describe your copy in your own words |
| agree a sale away from Discogs to avoid its fees | The Platform Behavior Policy (Marketplace Integrity) forbids it | Complete the order on Discogs |

A [backup](backups.md) of your own collection, wantlist and lists is a private file. The API terms do not say whether you may keep one, or for how long: item 5 limits storage to what your use needs, and item 3 forbids passing on collections and wantlists. Keep backups on your own machine, for yourself, and delete the ones you no longer need. agent-discogs sends them nowhere and has no command that shows them.

A 429 answer means that a minute's requests are used up. Wait, and go on: reaching the limit breaks no term, getting around it can.

The page that agents read, with the questions that the terms leave open, is `agent-discogs skills get core --ref responsible-use`.
