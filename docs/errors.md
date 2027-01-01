# Errors

## Layout

If Discogs or a proxy repeats an active credential in an error, the CLI replaces it with `(hidden)` before shortening the message. This applies to every command, including `auth login`, and to JSON, saved errors and the [`--debug` log](debugging.md).

The CLI maps API errors to recovery-oriented messages with suggested next steps:

```
✗ Release 999999999 not found.
  Try: agent-discogs search "<title>"
✗ Authentication failed with DISCOGS_TOKEN.
  Get a token at discogs.com/settings/developers. Export DISCOGS_TOKEN in your shell. agent-discogs status shows local configuration only. Verify the terminal account with agent-discogs --fresh auth whoami.
✗ Rate limited: 0/60 requests left this minute.
  Retry in 30s. Discogs reported 60 req/min for the credentials in use (token).
✗ Not cached: GET /releases/352665
  Rerun without --cached to fetch it from the API.
✗ --owned reads your own Discogs account, but no credentials are set.
  Get a token at discogs.com/settings/developers. Export DISCOGS_TOKEN in your shell. Or use OAuth. agent-discogs status shows local configuration only. Verify the terminal account with agent-discogs --fresh auth whoami.
✗ Connection error: [Errno 61] Connection refused
  Check your network and retry.
✗ Connection error: 407 Proxy Authentication Required
  Retrying will not help: check your proxy, protocol, or network configuration.
✗ Cache error at /home/me/.cache/agent-discogs/cache.db: could not vet the database file: PermissionError: /home/me/.cache/agent-discogs/cache.db is not a regular file owned by the current user
  Fix the permissions or ownership of /home/me/.cache/agent-discogs and the files in it, or delete /home/me/.cache/agent-discogs/cache.db and any cache.db-wal or cache.db-shm beside it by hand. --fresh skips the cache.
```

Each error is a `✗` line with the message, then the hint, when there is one, on the next line, indented by two spaces. The same message and hint are `message` and `hint` in the `--json` envelope.

## Errors under --json

Errors under `--json` are a JSON document on stdout with exit code 1:

```json
{"error":{"code":"not_found","message":"Master @m... not found.","hint":"Try: agent-discogs search \"<title>\"","retryable":false,"status":404}}
```

Running out of `--max-requests` is no error: [A run stopped by --max-requests](json-output.md#a-run-stopped-by---max-requests) tells the two apart. Under `--jsonl`, an error of one ref is an `error` record holding the same object, and an error of the whole command (a rejected flag, a client that cannot be built, credentials that name no user for `get owned` or `--owned`) is this envelope, on one line ([JSON Lines](json-output.md#json-lines---jsonl)). Before any request, `invalid_argument` rejects `--json` with `--jsonl` (`--json and --jsonl are two output formats: pass one.`), `--jsonl` or `--progress` on a noun that takes no refs ([Flags per noun](commands.md#flags-per-noun): `--jsonl and --progress need a command that accepts several refs, and 'get collection' takes no ref: use --json.`), and `--progress` or `--resume` without `--jsonl` (`--progress requires --jsonl.`, `--resume requires --jsonl.`); `--full` without either keeps its message, `--full requires --json.` `get release --include` needs `--json` or `--jsonl` too, and is rejected with `-v` or `--full` (`--include does not go with -v: ...`). It also rejects a `--resume` file it cannot use, as [below](#a---resume-file-that-cannot-be-used).

Codes:

- `not_found`: a `get release --master-year` whose master was deleted carries one in `master_year_error`, with the release printed and exit 0 (see [release](commands.md#release))
- `seller_settings_required`
- `auth_required`
- `forbidden`
- `rate_limited`: with `retry_after` in whole seconds, rounded up, when Discogs sends a usable `Retry-After`, as seconds or an HTTP date; `0` means retry now; and `limit`/`remaining` for the current minute when Discogs reports them
- `cache_miss`: only under `--cached`; a `get wantlist --for-sale` want whose stats are not cached carries one in its own row, with exit 1, and a `get release --master-year` whose master is not cached carries one in `master_year_error`, with the release printed and exit 0 (see [--cached](caching-and-budget.md#--cached-and---fresh))
- `cache_error`: with `path`, the cache database, when the cache has a location; see [Cache errors](caching-and-budget.md#cache-errors)
- `keychain_error`: the macOS Keychain could not read, store or remove the token of `auth login`; see [Keychain errors](#keychain-errors)
- `api_error`
- `connection_error`
- `bad_response`: Discogs answered with something the CLI cannot read: a non-JSON page, data that does not fit the expected shape, or a malformed results page; never your arguments, so retry later, with `--fresh` if the same error repeats. One kind is not worth retrying: a value written in a format the CLI does not know (an amount of `get collection --value`, or a profile with no currency code). Its message names the field, never the value, and its hint says the format is unknown and asks for a report at https://github.com/jmfontaine/agent-discogs/issues
- `collection_changed`: an unfiltered `get collection --random` read a page holding fewer records than page 1's total puts on it, as when the collection changed after page 1 was cached; no record prints, and the hint says to rerun with `--fresh` (see [--random](commands.md#--random))
- `invalid_argument`
- `unexpected`: the message names the exception class

### Whether a retry can help

`error.retryable` says whether sending the failed request again, unchanged, may help:

| `retryable` | Meaning | Errors |
|---|---|---|
| `true` | It may, once `retry_after` seconds are over: `0` means at once, and a `rate_limited` without one needs about 60 seconds | `rate_limited` with credentials; `connection_error` from a refused or dropped connection or a timeout; `bad_response` for a response the CLI could not read; `api_error` with a 5xx `status` |
| `false` | It fails the same way until something else changes, as the hint says | `rate_limited` without credentials; `connection_error` from a proxy, protocol or network configuration; `bad_response` for an unknown format; `not_found`, `seller_settings_required`, `forbidden`, and `auth_required` with a `status`; `api_error` with another 4xx `status`, except 408, 409, 423 and 425 |
| absent | Unknown: go by `code`, `status` and `hint` | Every other error: one raised before any request (`invalid_argument`, or `auth_required` without a `status`), `cache_miss`, `cache_error`, `keychain_error`, `collection_changed`, `unexpected`, an `api_error` with a `status` not named above, and the `bad_response` of a `search --added-since` whose results are out of date order: a rerun may read the same cached responses, and only `--fresh` asks Discogs again |

It is advice about that request, and the CLI does nothing with it: it never retries, and `--resume` runs no finished input again ([Retrying failures](json-output.md#retrying-failures)). Every error object can carry it: the envelope, the `error` of one input or one row, that of a `--jsonl` record and `master_year_error`. A read that stopped early is no error, so what reports the stop (`stop_reason`, `"complete": false`) never has it. Versions before 0.8.0 wrote none, so in a file saved by one, absent means unknown too.

## A --resume file that cannot be used

`--resume FILE` ([Resuming a run](json-output.md#resuming-a-run---resume)) fails with `invalid_argument` when it cannot use the file as the run of this command. All but a failed write come before any request and leave an existing file unchanged. A file that did not exist can be left behind, empty, when it was created but could not be locked.

The cases, each with its message:

- another command: `run.jsonl holds the run of another command: its input 2 is @r352665, not @r847868. Repeat the command that started it, or pass another file.` It names the first difference: the noun (`it runs 'get stats', not 'get price'`), the number of inputs (`it has 3 inputs, not 2`), an input, or the options (`its options differ (--fresh, --limit)`);
- a damaged line: `run.jsonl: line 3 is not a record. Delete the line to run its input again, or pass another file to start over.` A line where an object holds the same key twice, or a value is a bare `NaN`, `Infinity` or `-Infinity`, is not a record either. A line that is a record can also name the wrong input or repeat a finished one, and the message says so;
- no run at all, or a damaged first line: `run.jsonl is not a run --resume can continue: its first line is not the one this version writes. Pass another file, or delete this one to start over.`;
- a file another `--resume` command has open: `run.jsonl is in use by another --resume command. Wait until that one ends, or pass another file.` Nothing is wrong with the command or its refs;
- a symbolic link, or anything but a regular file: `--resume cannot use run.jsonl: a symbolic link. Pass the file itself.`, or `--resume cannot use run.jsonl: not a regular file.` A file put in its place at the very moment it is opened is refused too (`it was replaced as it was opened. Run the command again.`);
- a path it cannot open, lock or write: `--resume cannot use run.jsonl: Permission denied.` When a write fails during the run, as on a full disk, this ends the command after the records already printed, and the last line may be cut short. Free some space and run it again. `Operation not supported` or `No locks available` can mean a file system without locks: use a file on a local disk.

A last line cut short is no error: the command drops it and runs its input again.

## Authentication failed (401)

A 401 names the credentials that were sent, as `status` reports them: `DISCOGS_TOKEN`, the consumer key/secret, OAuth (with the variables behind each), or the token `auth login` stored, and says what to check. A consumer key and secret identify an app, not a user, so that hint also points at `DISCOGS_TOKEN` or OAuth for price suggestions.

Check the source with `agent-discogs status`. It shows local configuration only. For `Authentication failed: no credentials are set.` or a rejected token, get a token from [Discogs](https://www.discogs.com/settings/developers) and set it in your own terminal, never in chat.

- **macOS:** for `Authentication failed with the token stored in the macOS Keychain.`, run `agent-discogs auth login` to replace it. Environment credentials override the Keychain. If the error names `DISCOGS_TOKEN`, update or unset that variable instead. Unset any remaining app or OAuth credentials before relying on a stored token.
- **Linux:** export `DISCOGS_TOKEN` in your shell.
- **Windows:** set `$env:DISCOGS_TOKEN` in PowerShell.

After fixing a token or OAuth credentials, run `agent-discogs --fresh auth whoami`. This checks the account in this terminal, not necessarily the desktop server's account. Without `--fresh`, the CLI may return a cached identity. With app-only credentials, check the key and secret and retry a catalogue lookup instead.

## --owned, --in-wantlist, get owned, get collection, get lists and get wantlist need a user

`--owned`, `--wanted`, `--in-wantlist` (on `get inventory`), `get owned`, `get collection`, `get lists`, `get wantlist`, `backup` and `auth whoami` read the authenticated user's own data (the collection, the wantlist, the lists, the username), so they need credentials that name a user: a token or OAuth. When `agent-discogs status` shows `consumer` or `none`, they fail with `auth_required` before any request is sent (the budget footer is absent):

- `--owned reads your own Discogs account, but no credentials are set.` (no credentials), or `--owned reads your own Discogs account, but a consumer key/secret identifies an app, not a user.` (`--wanted reads ...`, `--in-wantlist reads ...`, `get owned reads ...`, `get collection reads ...`, `get lists reads ...`, `get wantlist reads ...`, `backup reads ...` and `auth whoami reads ...` for the others);
- the hint explains [how to set a token on your system](#authentication-failed-401) or use OAuth. On macOS a consumer key and secret also override the stored token.

Under `--json` this is the usual envelope, without `status`, since no HTTP response exists. A 401 on a request that was sent is the [Authentication failed](#authentication-failed-401) case above; a 403 on the collection keeps the generic `forbidden` error.

`get list` needs no user: any credentials read a public list, a consumer key/secret included. Someone else's private list fails with the error Discogs' status maps to (`not_found`, `auth_required` or `forbidden`); a `not_found` list's hint reads `get lists shows your own list ids; another user's private list cannot be read.` instead of suggesting a search, which finds no lists.

`get inventory` needs no user: Discogs shows anyone a seller's For Sale listings, so it reads with any credentials, a consumer key/secret included. Only `--in-wantlist` and `--owned` need one.

## A seller Discogs does not know

`get inventory` with a username Discogs does not know fails with `not_found`, and the hint points at the username rather than suggesting a search, which finds no sellers:

```
✗ Inventory nobody not found.
  Check the username on the seller's Discogs page, discogs.com/user/<username>: search finds no sellers.
```

Only a 404 from the seller's inventory pages gives this hint. A 404 from another request of the same command, such as the `--in-wantlist` read of your wantlist, keeps the usual `not_found` hint.

## Keychain errors

A token stored by [`auth login`](commands.md#auth) lives in the macOS login Keychain. When the Keychain cannot read, store or remove it (a locked keychain, a refused write), the command exits 1 with `keychain_error`, as text or the `--json` envelope:

```
✗ macOS Keychain error: could not read the stored token: no answer after 30s (the keychain may be waiting for its password)
  Unlock the login keychain and retry, or set DISCOGS_TOKEN, which is used instead of the stored token.
```

The message is `macOS Keychain error: could not <action>: <detail>`, where the action is `read the stored token`, `store the token` (`auth login`) or `remove the stored token` (`auth logout`), and the detail is what `security` said, or the timeout above: a read gives up after 30 seconds without an answer, since the keychain may be waiting for its password in a dialog nobody answers. A failed read is the only one an ordinary command meets, since the Keychain is read only when no `DISCOGS_*` variable selects credentials; its hint offers `DISCOGS_TOKEN` as a way around it. The hint of a failed store or remove is `Unlock the login keychain and retry.` With nothing stored, a locked keychain is no error: commands run as `none`.

## Profile errors

[`profile`](commands.md#profile) prints its errors on stderr, with nothing on stdout, and exits 1. A message can name the file, never quote it. A missing file is no error: `profile show` says `No collector profile.` on stderr and exits 0.

| Message | Commands | What to do |
|---|---|---|
| `The collector profile has no location: there is no home directory, and XDG_CONFIG_HOME is not an absolute path.` | all three | Set `XDG_CONFIG_HOME` to an absolute path |
| `<path> already exists, and profile init never overwrites it.` | `init` | Edit the file, or move it away to start from the template |
| `Cannot create <path>: <reason>.` | `init` | Check the directories that lead to it, their permissions and the free space, or set `XDG_CONFIG_HOME` to another absolute path. |
| `Could not finish writing <path>: <reason>.` | `init` | The disk may be full. Check the file, which may be incomplete, and move it away, then run `init` again |
| `Cannot read <path>: <reason>.` | `show` | Check the permissions of the file and of the directories that lead to it, then retry |
| `Cannot read <path>: line 3 is not valid UTF-8.` | `show` | Save the file as UTF-8 |
| `<path> is a symbolic link, which agent-discogs does not follow there.` | `init`, `show` | Put the file itself in its place. A directory that leads to it can be a link |
| `<path> is not a regular file.` | `init`, `show` | Move away what is there, such as a directory, then run `agent-discogs profile init` |

## Backup errors

[`backup`](commands.md#backup) prints an error on stderr and exits 1. `backup all` prints each failed backup on stdout instead, under a line such as `Wantlist: not saved`, and goes on with the next one. After any error, the backup it names added no file, and earlier files are as they were.

| Message | Sent | What to do |
|---|---|---|
| `backup reads your own Discogs account, but ...` | nothing | Set a token or OAuth credentials ([above](#--owned---in-wantlist-get-owned-get-collection-get-lists-and-get-wantlist-need-a-user)) |
| `backup reads everything from Discogs, so it cannot run under --cached. Run it without --cached.` | nothing | Drop `--cached` |
| `--output needs a directory ('' given).` | nothing | The value is blank: check the variable it comes from. Without `--output`, the command is a usage error (exit 2) |
| `backup list takes list IDs, plain numbers such as 123 ('Pressings' given). ...` | nothing | Use the numbers `agent-discogs get lists` shows |
| `List 999 is not one of your own lists, so nothing was saved. ...` | the username and the list of your lists | Check the ID with `agent-discogs --fresh get lists`. Someone else's list cannot be saved, even a public one |
| `Cannot write a backup in <directory>: <reason>` | nothing, or the whole read when the disk fills up | Check the directory, its permissions and the free space |
| `Cannot write a backup in <directory>: its file system cannot add a finished file without a risk to the others; use a directory on another one` | nothing | Give another directory, then copy the file: this one has neither hard links nor a rename that refuses a name already taken, as with exFAT on macOS ([Files](backups.md#files)) |
| `The number of copies changed from 250 to 251 while they were read.`, `Discogs sent the copy with ID 1 twice.`, `Discogs counts 250 copies but sent 249.` | up to the page that shows it | The collection, the wantlist or the lists changed during the read, or Discogs sent an incomplete answer. Run the backup again |
| `The copy with ID 1 is in folder 9, which is not in the list of folders.`, `The copy with ID 1 has a value for field 9, which is not in the list of custom fields.` | up to that copy | A folder or a custom field changed during the read. Run the backup again |
| `Discogs did not send all the folders.`, `Discogs did not say how many copies there are.`, `Discogs sent a copy without its ID.`, `Discogs sent list 21 without its items.`, `Discogs sent list 21 for list 22.` | up to that answer | Discogs sent an incomplete answer. Run the backup again later |

A failed request keeps its own message, such as [Rate limited](#rate-limited-429): put `--wait` before the command, since a backup is never saved in part.

## get owned argument errors

`get owned` takes release and master refs; a raw id is a release. Another typed ref fails with `invalid_argument` before any request for it: `@a3857 is an artist, not a release or a master. Use a release or master ref or ID with 'get owned'.` With several refs, that ref's block reports it and the others still run (exit 1). A 429 during the collection read of a master ref is no error: the master answers from the part read, or reads `owned ?` (exit 0; see [get owned](commands.md#a-master-any-pressing)).

## get lists and get list argument errors

Before any request, with `invalid_argument` (no budget footer): `get lists` with a ref (`get lists takes no ref: it lists your own lists. Open one with get list ID.`) or a flag it does not take; `get list` with anything but a plain number, such as a typed ref (`get list takes a list id, a plain number such as 123 ('@r123' given): lists have no ref prefix.`; with several ids, that id's block reports it and the others still run), or with a flag it does not take. Which flags each noun takes is in [Flags per noun](commands.md#flags-per-noun).

## get collection argument errors

Before any request, `get collection` rejects with `invalid_argument` (no budget footer): a ref (`get collection takes no ref: it lists your own collection.`); an empty filter (`--style needs a value: a filter matches a whole value, ignoring case, with * for any run of characters.`, the same for `--format`, `--genre`, `--year`, `--label`, `--artist` and `--title`), an `--artist-ref` that is not one artist ref or ID (`--artist-ref takes one artist ref or ID, such as @a3857 or 3857 ("@r123" given).`) or an empty `--folder` (`--folder needs a folder name, as get collection prints it (· folder Jazz).`); an unknown `--sort` key (`--sort 'price' is not valid for 'get collection'. Keys: label, artist, title, catno, format, rating, added, year.`); `--desc` without `--sort`; `--fields` with `--json --full` (`--fields does not apply with --json --full: --full prints each record's notes as Discogs sends them, by field id. Drop --full, or --fields.`); `--fields` on any other noun (`--fields does not apply to 'get release'. ...`); a flag of another noun (`--country`, `--owned`, `--for-sale`, ...); and a flag in a combination [Flags per noun](commands.md#flags-per-noun) does not allow (`--after` without a filter; `--max-requests` without a filter, `--count-by`, `--distinct` or `--duplicates`, where `--release-type all` is no filter; `--page` with a filter: use the `Continue scan:` / `Next page:` command). See [get collection](commands.md#collection).

An unknown or ambiguous `--folder` is also `invalid_argument` (exit 1), but it is raised once the username and the folder list are read (before the fields list, with `--fields`), so it costs up to two requests (none on a rerun while both are cached) and the budget footer is printed: `--folder "Jazzz" matches no folder. Your folders: All, Uncategorized, Jazz, To Sell.`, or `--folder "JAZZ" matches more than one folder: Jazz (id 8), jazz (id 9).`

`get collection --value` takes no other `get collection` flag: `get collection --value --limit 5` fails with `--value takes no other get collection flag (--limit given): it prints your collection's value, not a listing.`; `--fields` fails the same way (`--fields given`).

`get collection --count-by` reads the whole collection, so with it a flag that needs a page or an order fails (`--count-by reads the whole collection, so it takes no --limit, --page, --after, --sort or --desc (--limit given).`), and so do `--fields` and `--json --full` (`--count-by prints counts, not records, so it takes no --full.`). `--top` fails without `--count-by` (`--top needs --count-by KEY: it keeps the N largest counts.`) and below 1 (`--top must be 1 or more (0 given).`). An unknown key (`--count-by price`) is click's usage error: exit 2, text on stderr. A 429 on a page after the first is no error: the counts of the pages read are printed, flagged incomplete (see [--count-by](commands.md#--count-by)).

`get collection --duplicates` reads the whole collection too, so with it a flag that needs a page or an order fails (`--duplicates reads the whole collection, so it takes no --limit, --page, --after, --sort or --desc (--sort given).`), as does `--top` (`--top needs --count-by KEY: ...`). `--count-by` and `--duplicates` together fail with `--count-by and --duplicates each replace the listing with a view of the whole collection: give only one.` An unknown kind (`--duplicates label`) is click's usage error: exit 2. A 429 on a page after the first is no error: the groups of the pages read are printed, flagged incomplete (see [--duplicates](commands.md#--duplicates)).

`get collection --distinct` takes the same flags as `--duplicates` and fails the same way (`--distinct reads the whole collection, so it takes no --limit, --page, --after, --sort or --desc (--page given).`), on an unknown kind too (see [--distinct](commands.md#--distinct)).

`get collection --random [N]` takes N from 1 to 100 (`--random must be between 1 and 100 (0 given).`) and, as a draw has no page and no order, a flag that needs one fails (`--random draws from the whole collection, so it takes no --limit, --page, --after, --sort or --desc (--limit given).`). Two of `--count-by`, `--distinct`, `--duplicates` and `--random` fail with the `each replace the listing` message above, and `--max-requests` without a filter fails as for `get collection` alone. A ref after `--random` is read as N, so `get collection --random @r847868` is click's usage error (exit 2). An unfiltered draw fails with `rate_limited` on a 429 on any page it reads; a filtered one keeps the records scanned before a 429 after the first page (see [--random](commands.md#--random)).

## get wantlist argument errors

Before any request, `get wantlist` rejects with `invalid_argument` (no budget footer): a ref (`get wantlist takes no ref: it lists your own wantlist.`); a flag that goes with `--for-sale` used without it, or `--page` with it (use the `Continue scan:` command; [Flags per noun](commands.md#flags-per-noun) says which); an unknown `--currency` code (`--currency must be one of USD, GBP, EUR, CAD, AUD, JPY, CHF, MXN, BRL, NZD, SEK, ZAR ('xyz' given).`); `--max-requests` below 3 with `--for-sale` (`--max-requests must be 3 or more with --for-sale (2 given): the username, a wants page and one want's stats, which a cold cache or --fresh sends on every run.`); `--max-price` without `--currency`; a negative `--max-price`.

Under `--for-sale`, a 429 on a stats request ends the scan with the rows kept instead of an error, and a `--cached` miss on one want's stats is reported in that want's row (text `· ✗ Not cached: GET /marketplace/stats/5`, JSON `error.code == "cache_miss"`) with exit 1; the rest of the page still prints. See [get wantlist](commands.md#wantlist).

## get stats argument errors

Before any request, `get stats` rejects with `invalid_argument` (no budget footer): an unknown `--currency` code (`--currency must be one of USD, GBP, EUR, CAD, AUD, JPY, CHF, MXN, BRL, NZD, SEK, ZAR ('xyz' given).`), and a flag it does not take (`--limit does not apply to 'get stats'. 'get stats' takes --currency, --max-requests.`; [Flags per noun](commands.md#flags-per-noun)). A ref that is not a release fails that ref only, with no request for it ([A ref the noun cannot take](#a-ref-the-noun-cannot-take)). A 404, a 429 or a `--cached` miss on a ref's release or Marketplace stats fails that ref too, never printing half its numbers; the other refs still run, and the command exits 1 (see [stats](commands.md#stats)).

## get releases and get versions argument errors

Before any request, with `invalid_argument` (no budget footer): a blank value (empty, or only spaces) of `--role`, `--year`, `--country`, `--format` or `--label` (`--year needs a year, such as 1999 ('' given).`; when several are blank, the first of that list is reported), and a blank or unknown `--sort` key (`--sort '' is not valid for 'get releases'. Keys: year, title, format.`, also on `get collection` and `get inventory`), and `--desc` without `--sort` (`--desc needs --sort <key>.`). A flag the noun or ref does not take is reported as such first: `get releases @l647 --role ''` gets the label catalogue message, `get releases @a3857 --year ''` the `--year filters versions and label catalogues` one.

## get versions --market argument errors

Before any request, with `invalid_argument` (no budget footer): `--currency` without `--market` (`--currency needs --market with get versions.`), an unknown `--currency` code (the message `get stats` gives), `--max-price` (`get versions` takes none), and `--market` on any other noun. During the lookups, a 429 is no error: the rows read keep their numbers, the rest are unchecked, and the command exits 0 (see [--market](commands.md#--market)); any other failure of a lookup is the usual error for the whole command.

## get inventory argument errors

Before any request, `get inventory` rejects with `invalid_argument` (no budget footer): `--wanted` (`get inventory takes no --wanted: to keep only the listings whose release is on your wantlist, use --in-wantlist.`); anything but exactly one username (`get inventory takes exactly one username (2 given).`; none at all is a usage error, exit 2) or a blank one; a `--condition` or `--sleeve` that is not a Discogs grade (`--condition must be a Discogs grade: M, NM, VG+, VG, G+, G, F or P, or its full name such as 'Very Good Plus (VG+)' (any case; 'mint-' given).`); a blank `--ships-from`; an unknown `--currency` code; `--max-price` without `--currency` and `--currency` without `--max-price` (`get inventory` only; on `get wantlist` the currency stands alone); a negative or non-finite `--max-price` (a value that is not a number at all, such as `abc`, is click's usage error: exit 2, text on stderr); an unknown `--sort` key (keys: listed, price, item, artist, label, catno) or `--desc` without `--sort`; a flag of another noun (`--for-sale`, `--role`, ...); a flag used without what it needs (`--after` without a filter, `--max-requests` without a filter or `--owned`: `get inventory` alone pages server-side), or `--page` with a filter (use the `Continue scan:` / `Next page:` command), see [Flags per noun](commands.md#flags-per-noun). A username starting with `-` goes after `--` (`get inventory -- -name`). See [get inventory](commands.md#inventory).

A 429 after the first page of a filter scan keeps the rows matched so far, and `--in-wantlist` stopped short by `--max-requests` or a 429 scans nothing and prints an empty capped page, exit 0 (see [get inventory](commands.md#inventory)); a `--cached` miss on the username, a wants page or an inventory page fails with `cache_miss`.

## auth login under --cached

`auth login` must send its token check to Discogs, so it refuses `--cached` before it asks for the token, reads stdin, sends anything or looks for the Keychain: `invalid_argument`, exit 1, on every system.

```bash
agent-discogs --cached auth login   # error
```

```
✗ auth login must check the token with Discogs, so it cannot run under --cached. Run it without --cached.
```

`auth logout` sends nothing, so `--cached` changes nothing there.

## A global flag after the command

`--cached`, `--fresh`, `--max-age`, `--debug`, `--budget-json`, `--wait` and `--color` are options of `agent-discogs` itself and go before the command (`agent-discogs --fresh get collection --value`). Typed after it, click rejects them: exit 2, text on stderr (under `--json` too), and nothing is sent to Discogs. The error says where the flag goes, with the command's canonical name (`get` for `fetch` or `show`):

```
Usage: agent-discogs get [OPTIONS] {artist|...|ids} REF...
Try 'agent-discogs get --help' for help.

Error: No such option '--fresh'. It is a global option: put it before the command, as in 'agent-discogs --fresh get ...'.
```

`--color never` and `--color=never` both report `--color`, and the example spells it `--color never` whatever value was typed. Any other unknown option keeps click's message and its `Did you mean` suggestion, and so does a global flag after `mcp serve`, which takes none.

## A global option with mcp serve

Each global option is about one command, and [the MCP server](mcp.md) answers many calls. Each call has [arguments of its own](mcp.md#what-every-tool-takes) for the cache. So `mcp serve` refuses any global option given on its command line: exit 2, text on stderr, nothing on stdout.

```bash
agent-discogs --cached mcp serve   # error
```

```
Error: mcp serve takes no global option, and --cached was given. Run 'agent-discogs mcp serve'.
```

## mcp serve without its extra

`mcp serve` needs the MCP SDK, which only the extra `agent-discogs[mcp]` installs. Without it, the command exits 1 with nothing on stdout, and stderr says how to install it:

```
✗ mcp serve needs the MCP SDK, which this installation does not have. Install agent-discogs with its mcp extra: 'pipx install --force "agent-discogs[mcp]"', 'uv tool install "agent-discogs[mcp]"' or 'pip install "agent-discogs[mcp]"'.
```

Every other command works without the extra.

## A --max-age that is not a duration

[`--max-age`](caching-and-budget.md#limiting-age-with---max-age) takes a whole number of up to nine digits and one unit, `s`, `m` or `h`. Anything else is click's usage error, before any request: exit 2, text on stderr (under `--json` too):

```bash
agent-discogs --max-age 10 price @r352665   # error
```

```
Error: Invalid value for '--max-age': '10' is not a duration, which is a whole number and a unit: 30s, 10m or 1h.
```

With `--fresh` it is a usage error too: `--fresh and --max-age are mutually exclusive: --fresh reuses no cached response, whatever its age.`

## --json or --jsonl before the command

`--json`, `--jsonl`, `--progress` (and `--full`) are options of the commands that print JSON, so they go after the command. Typed before it, click rejects them the same way: exit 2, text on stderr, nothing sent. The error says where they go, with a fixed example (never the command line as typed):

```
Error: No such option '--json'. --json is an option of the command, not of agent-discogs: put it after the command, as in 'agent-discogs get release @r847868 --json'.
```

When the command takes no `--json` (`status`, `skills get`), the error names it: `..., not of agent-discogs, and 'agent-discogs status' takes no --json: put it after a command that takes it, as in 'agent-discogs get release @r847868 --json'.` The same goes for `--jsonl` and `--progress` on a command or noun that takes no ref list (`search`, `get collection`, `get inventory`). A `--full` typed before the command with them is named with them (`--json and --full are options of the command, ...`), and the example takes both; `--full` alone before the command keeps click's plain `No such option '--full'.`; a command that takes `--json` but not `--full` (`cache`) is named as taking no `--full`.

`--progress` is shown with the `--jsonl` it needs (`as in 'agent-discogs get release @r847868 --jsonl --progress', with the --jsonl it needs.`). `--json` typed with `--jsonl` or `--progress` gets one example per output format, since no command takes both: `put one output format after the command, as in 'agent-discogs get release @r847868 --json' or 'agent-discogs get release @r847868 --jsonl'.`

## A ref the noun cannot take

A ref is checked against its noun before any request for it, and fails that ref only, with `invalid_argument`; with several refs, the others still run. Two mistakes get the fix in the message:

- **A ref without its `@`** (`m3719`, `r847868`: one of the letters `a`, `r`, `m`, `l`, then digits): `m3719 is missing the @ of a ref: use @m3719 with 'get master'.` When the ref it stands for is the wrong type for the noun, the type error follows (`a3857 is missing the @ of a ref, and @a3857 is an artist, not a release. ...`). A raw number (`847868`), a list id (`get list 123`) and a seller's username (`get inventory r123`) are taken as they are.
- **A master where a release is needed** (`tracks`, `price`, `get release`, `get tracklist`, `get credits`, `get identifiers`, `get stats`): `@m3719 is a master, not a release. List its releases with 'agent-discogs get versions @m3719' and pass one release ref.` The master's number is never read as a release id.

Other malformed refs (an unknown letter after the `@`, letters among the digits as in `r12a`) keep their messages (`Invalid ref prefix in ...`, `Invalid ref format: ...`).

## Rate limited (429)

When Discogs answers 429, the error says how much of the minute is left (`Rate limited: 0/60 requests left this minute.`), and under `--json` the envelope carries `retry_after`, `limit`, and `remaining`, and says [whether a retry can help](#whether-a-retry-can-help).

With several refs, a 429 on a ref's own request fails that ref only: the later refs still run and send their uncached requests, which most likely fail the same way, unless [`--wait`](caching-and-budget.md#waiting-out-the-rate-limit-with---wait) delays them ([Several refs](commands.md#several-refs)). A read that keeps its partial result on a 429, such as the collection read several `get owned @m...` refs share, stays as its command's section describes ([No retries](caching-and-budget.md#no-retries)).

Without credentials, the hint adds `No credentials are set, and Discogs rejects every request without them: set DISCOGS_TOKEN in your environment.`; with any credentials it states the limit Discogs reported for them instead (`Discogs reported 60 req/min for the credentials in use (oauth).`), or the 60 req/min Discogs allows when the 429 carried no rate-limit headers.

See also [No retries](caching-and-budget.md#no-retries).

## API and unexpected errors

An API error the CLI has no specific message for reads `API error (503): <summary>`: the status once, then what Discogs said, collapsed to one line and cut at 200 characters. That summary is text from Discogs, or from whatever answered in its place, so a next step inside it (`Continue scan: ...`) is not the CLI's: the CLI's own advice is the hint, when there is one. Any other unexpected failure reads `Unexpected error: <exception class>: <message>`.

## Connection errors

A connection failure reads `Connection error: <cause>`, the cause summarized like an API error's: one line, cut at 200 characters.

The hint says to retry only when the failure is transient (a refused or dropped connection, a timeout); a proxy error or an unsupported URL scheme fails the same way every time, so the hint points at the proxy, protocol, or network configuration instead.

## Closed stdout

If the reader closes stdout early (`agent-discogs ... | head -1`), the CLI exits 1 without an error message. Under `set -o pipefail` that exit 1 is expected, not a failed lookup.
