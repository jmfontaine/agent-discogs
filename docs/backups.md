# Backups

The `backup` commands save your own collection, wantlist and lists to JSON files on your machine, so that you still have them when Discogs is down or your account is not available. Any JSON reader opens the files: they need neither Discogs, nor credentials, nor agent-discogs.

```bash
agent-discogs backup all --output ~/discogs-backups                # the three below, one file each
agent-discogs backup collection --output ~/discogs-backups         # every copy, with your folders and custom fields
agent-discogs backup wantlist --output ~/discogs-backups           # every want, with your notes and ratings
agent-discogs backup lists --output ~/discogs-backups              # all your lists, public and private
agent-discogs backup list 123 456 --output ~/discogs-backups       # these lists only
```

Each prints the file it wrote and what it holds:

```
Collection: 250 copies saved to /home/me/discogs-backups/discogs-collection-2026-12-26T101112Z.json
Wantlist: 120 wants saved to /home/me/discogs-backups/discogs-wantlist-2026-12-26T101114Z.json
Lists: 7 lists saved to /home/me/discogs-backups/discogs-lists-2026-12-26T101115Z.json
```

The commands read the account behind your credentials, so they need [a token or OAuth](errors.md#--owned---in-wantlist-get-owned-get-collection-get-lists-and-get-wantlist-need-a-user). They take no username, never prompt, and change nothing on Discogs.

## What backup all covers

`backup all` is **not a full account backup**. It covers three things: your collection, your wantlist and the lists you own.

- **What Discogs does not offer.** The only ratings it saves are those that come with your copies and your wants. The Discogs API has no list of all your ratings and no export of your reviews, so no backup can hold a rating of another release or the text of a review.
- **What is left out on purpose.** Your submissions and contributions, your seller inventory, your orders, your account settings, your profile, and Marketplace prices and valuations. Images are left out too.

There is no command that restores a backup: agent-discogs only reads Discogs. You enter the data again by hand, or with another tool.

## Files

`--output DIR` is required. The directory is created when it is missing. Each backup adds one new file, named after what it holds and when it was started, in UTC: `discogs-collection-<date>.json`, `discogs-wantlist-<date>.json`, `discogs-lists-<date>.json`, or `discogs-lists-selection-<date>.json` for lists chosen by ID. An earlier file is never changed or replaced: when the name is taken, the new file gets a number (`...Z-2.json`). Nothing deletes old backups either.

**They are private.** The files can hold personal notes, what you paid and private lists. On macOS and Linux, only your user account can read them, and the directories the command creates. A directory that exists keeps its permissions. On Windows, a file has the permissions of its directory, so choose one that only you can open. The files never hold your credentials, but they do hold your Discogs username. Keep them on machines you control: Discogs' terms restrict what you may pass on ([Discogs' terms and your account](responsible-use.md)).

**A file is whole or not there.** A backup is checked, written under a temporary name and only then given its own, in one step that adds the finished file or nothing, and that never replaces a file. When anything fails, no file is added. If you interrupt the command just after that step, the finished file stays, even if the command did not print its name. An interruption during that step, or a process killed at any time, can leave the temporary file, named `.<name>.<letters>.partial`, which you can delete.

That step needs a file system with hard links, or one that can refuse to rename a file to a name already taken. The usual ones of macOS, Linux and Windows do. A drive can have neither: on macOS, one formatted as exFAT or FAT, as many USB sticks are. The command tries the step before it reads anything, and on such a drive it saves nothing and exits 1 ([Backup errors](errors.md#backup-errors)): save to another directory, then copy the file.

## Completeness

Everything is read from Discogs anew: a backup neither reads nor fills the cache, so `--fresh` and `--max-age` change nothing and `--cached` is [refused](errors.md#backup-errors). Before a file is saved:

- the pages must hold as many different copies, wants or lists as Discogs says there are, with the same total on each page and nothing sent twice;
- the folder of each copy and the custom field of each value must be among the folders and fields saved with it;
- Discogs must have sent each list to save, with its items.

What fails a check is not saved, and the command exits 1 ([Backup errors](errors.md#backup-errors)). Discogs sends no number of items for a list, so nothing can confirm that a list's items are all there: the file holds every item Discogs sent.

A backup is not a snapshot of one moment, since Discogs has no such request. If you edit your collection while it is read, the checks catch only what they can see: another total, a copy sent twice, a folder or a field that is missing. They miss a note edited on a page already read, or a copy removed while another is added. Change nothing on Discogs during a backup, or run another one afterwards.

## Choosing lists

`backup list` takes the numbers that `agent-discogs get lists` shows, not names, since two lists can have the same name. An ID given twice is saved once. The command first reads the list of your lists. If one of the IDs is not there, it fetches no list and saves nothing, even when the ID is that of a public list of someone else.

The file has the format of `backup lists`. Its `scope` is `selection`, and `requested_ids` holds the IDs, even when they are all your lists: a list made later is not in it, so do not take the file for a backup of all of them.

## Partial success

`backup all` tries the collection, the wantlist and the lists one after the other, whatever became of the one before. It prints each outcome, keeps the files of those that succeeded, and exits 1 if any failed:

```
Collection: 250 copies saved to /home/me/discogs-backups/discogs-collection-2026-12-26T101112Z.json
Wantlist: not saved
✗ API error (503): Service Unavailable
Lists: 7 lists saved to /home/me/discogs-backups/discogs-lists-2026-12-26T101115Z.json
```

Then run the backup that failed on its own, here `backup wantlist`. All lists go in one file, so if one of them cannot be read, none is saved.

## Cost and --wait

A backup pages through your collection, your wantlist or the list of your lists, and **sends one more request for each list saved**. [What commands cost](caching-and-budget.md#what-commands-cost) says how many that makes. Discogs allows 60 requests a minute, and a backup that runs into the limit saves nothing. Put `--wait` before the command when it needs more than that, or when you do not know:

```bash
agent-discogs --wait backup all --output ~/discogs-backups
```

[`--wait`](caching-and-budget.md#waiting-out-the-rate-limit-with---wait) pauses until requests are left again, about a minute per 60 requests. It retries nothing. There is no `--max-requests` here, since a part of a backup is never saved.

## Unattended backups

The commands never ask for anything, so a scheduler can run them, such as cron, systemd timers or launchd. agent-discogs has no scheduler of its own. This crontab line makes a backup each Sunday at 03:00:

```
0 3 * * 0  . "$HOME/.discogs-env" && /home/me/.local/bin/agent-discogs --wait backup all --output "$HOME/discogs-backups"
```

- **Credentials.** A scheduled job does not read your shell's startup files. Set `DISCOGS_TOKEN` for the job, here in a file only you can read. On macOS, the token stored by [`auth login`](commands.md#auth) works as long as the login keychain is unlocked.
- **Exit status.** 0 means that every file was saved. On 1, read the output, which says what failed. With an `--output` that is blank, as from an unset variable, the command fails before it sends anything.
- **Old files.** Each run adds files. Delete the ones you no longer need yourself.

## Format

Each file is one JSON object in UTF-8. All of them start with the same keys:

| Key | Value |
|---|---|
| `backup_type` | `collection`, `wantlist` or `lists` |
| `format_version` | `1`. It changes when a program that reads the earlier files would misread the new ones; new keys alone do not change it |
| `created_at` | When the backup was started, in UTC. Everything in the file was read then or later |
| `username` | Whose data it is |
| `count` | How many copies, wants or lists the file holds |

Values are as Discogs sent them: notes with their line breaks, descriptions with their Discogs markup, dates as written, a `rating` of 0 for none and a `year` of 0 when unknown. Characters that show nothing or reorder text are written as JSON escapes, which a JSON reader turns back. Every key below is always there. A value Discogs did not send is `null`, or an empty list.

### Collection

| Key | Value |
|---|---|
| `folders` | Every folder, empty ones too: `id`, `name`. Discogs lists "All" (0), which holds every copy, among them |
| `fields` | Every custom field, unused ones too: `id`, `name`, `type` (`dropdown` or `textarea`), `position`, `public`, `options` (the choices of a dropdown, in order) and `lines` (the height of a text area) |
| `copies` | One object per copy, below |

| Key of a copy | Value |
|---|---|
| `instance_id` | The copy. Two copies of one release have the same `release_id` and different `instance_id`s |
| `release_id` | The release |
| `folder_id` | The `id` of its folder in `folders` |
| `date_added`, `rating` | When you added it, and your rating of the release |
| `field_values` | What you recorded on it: `field_id`, the `id` of a field in `fields`, and `value`. The media and sleeve grades and your notes are such values |
| `release` | The pressing: `title`, `artists` (`id`, `name`, `name_variation`, `join`), `labels` (`id`, `name`, `catalog_number`), `formats` (`name`, `quantity`, `descriptions`, `text`), `year`, `master_id`, `genres`, `styles` |

```json
{
  "instance_id": 148842233,
  "release_id": 352665,
  "folder_id": 5,
  "date_added": "2015-11-30T10:54:13-08:00",
  "rating": 4,
  "field_values": [
    {"field_id": 1, "value": "Very Good Plus (VG+)"},
    {"field_id": 3, "value": "Skips on B2.\nSigned."}
  ],
  "release": {"title": "The Downward Spiral", "year": 2004, "...": "..."}
}
```

### Wantlist

`wants` has one object per want: `release_id`, `rating`, `notes` (your note, or `null`) and `release`, as in a copy.

### Lists

| Key | Value |
|---|---|
| `scope` | `all` (`backup lists`, `backup all`) or `selection` (`backup list`) |
| `requested_ids` | Only in a selection: the IDs asked for |
| `lists` | One object per list: `id`, `name`, `description`, `public`, `created_at`, `modified_at` and `items` |

`items` keeps the order of the list, and an item that is there twice. Each has `type` (`release`, `master`, `artist` or `label`), `id`, `display_title` and `comment`.
