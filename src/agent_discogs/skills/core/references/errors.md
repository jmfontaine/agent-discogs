# Errors

A failed command exits 1. In text, its error is a `✗` line with a hint on stderr; with several refs, a failing ref's `✗` block takes its place among the others on stdout, and under `--cached` a `get wantlist --for-sale` want whose stats are not cached is a row ending `· ✗ Not cached: ...`. Under `--json` the error is a document on stdout.

Errors and `--debug` logs replace active credentials repeated by Discogs or a proxy with `(hidden)`. Check for private data such as usernames and searches before sharing a trace.

## Error codes

With `--json`, errors are a JSON document on stdout and exit code 1: `{"error":{"code":"not_found","message":"Master @m... not found.","hint":"Try: agent-discogs search \"<title>\"","retryable":false,"status":404}}`. Branch on `error.code`: `not_found`, `seller_settings_required`, `auth_required`, `forbidden`, `rate_limited`, `cache_miss` (only under `--cached`), `cache_error` (the local cache is unusable; `path`, if any, names the database), `keychain_error` (the token `auth login` stores; relay it to the user), `api_error`, `connection_error`, `bad_response` ([below](#bad_response)), `collection_changed` (rerun with `--fresh`), `invalid_argument`, `unexpected` (the message names the exception class).

`error.retryable`: `true`, repeating the request unchanged may help, after `retry_after` (`0`: now; none on a `rate_limited`: ~60s); `false`, it will not: do what the hint says. Absent: unknown (`invalid_argument`, `cache_miss`, `collection_changed`, a broken `--added-since` date order, records saved before 0.8.0, ...): go by code, `status` and hint. Advice only: nothing retries for you. A `stop_reason` is no error and has none.

## auth_required

**`auth_required` (401, exit 1):** the message names the credentials that were sent, in the mode `status` reports. The hint says what to check for them (the personal access token, the OAuth access token, or a consumer key, which names an app and no user) and points at `agent-discogs status`. Relay it to the user, who fixes the credentials.

**`auth_required` before any request (`--owned`, `--wanted`, `--in-wantlist`, `get owned`, `get collection`, `get lists`, `get wantlist`, `auth whoami`):** these read the user's own account, so they need `token` or `oauth` in `status`. Under `consumer` or `none` they fail without sending anything: message `--owned reads your own Discogs account, but no credentials are set.` (or `... but a consumer key/secret identifies an app, not a user.`; each names itself, as in `get owned reads ...`). The hint says how to set a token or OAuth credentials (on macOS, `agent-discogs auth login` first). No `status` field in the JSON envelope. A 403 stays the generic `forbidden`. `get list` needs no user: any credentials read a public list, and someone else's private list fails as Discogs answered (`not_found`, `auth_required` or `forbidden`). Neither does `get inventory` alone: Discogs shows anyone a seller's For Sale listings; an unknown seller is `not_found`, hinting to check the username.

## rate_limited

**`rate_limited` (429, exit 1):** the message says what is left of the minute (`Rate limited: 0/60 requests left this minute.`; `Rate limit exceeded.` when Discogs sent no rate-limit headers), with `limit`/`remaining` in JSON when Discogs sends them. The hint starts with the wait (`Retry in 30s.`, `retry_after` in JSON, whole seconds rounded up; `Wait a moment and retry.` without a usable `Retry-After`), then the limit that applies:

- With credentials, the limit Discogs reported for them (`Discogs reported 60 req/min for the credentials in use (oauth).`), or the 60 it allows when the 429 named none. Wait, continue with `--cached`, or run a long read with [`--wait`](commands.md#global-flags).
- Without any credentials, `No credentials are set, and Discogs rejects every request without them: export DISCOGS_TOKEN=<token>.`

## bad_response

**`bad_response` (exit 1):** Discogs answered with something the CLI cannot read: a non-JSON body (a gateway error page), a record that does not fit the SDK's models, or a malformed results page (`"results" is an object, expected an array`). The message names the problem (a validation failure names its first failing field, never the value). Never caused by your arguments: retry the same command in a moment, which asks Discogs again (such a response is not cached). `--fresh` matters only for `search --added-since`, whose responses are cached before its order check fails.

**`bad_response` with an unknown format (exit 1):** `get collection --value` cannot parse an amount, or the profile's `curr_abbr` is absent or malformed. The hint asks for a report at https://github.com/jmfontaine/agent-discogs/issues.

## cache_error

The local response cache cannot be used: its directory cannot be created, `cache.db` is not a regular file you own, SQLite cannot open it, or it has no location (no home directory and no absolute `XDG_CACHE_HOME`). Or `cache clear` could not purge it (locked, read-only, or damaged; left as it was). The message says what failed, the hint what to fix. Relay both to the user; `--fresh` still works meanwhile (not for `cache clear`).

## connection_error

The message names the cause, never a header's value. `Check your network and retry.`: a refused or dropped connection or a timeout; one retry may succeed. `Retrying will not help: ...`: a proxy, URL-scheme or protocol failure; fix the configuration.

## invalid_argument

`--limit` takes 1-100, `--page` starts at 1, and a search needs a query or at least one non-blank search filter (`--year`, `--catno`, ...; a type prefix or `--release-type` alone is not enough). A blank (empty, or only spaces) `get releases`/`get versions` filter or `--sort` is rejected too, never ignored: `--role needs a credit role, such as Main or Remix ('' given).` These fail before any request, so they cost nothing. Three errors come after lookups: a failed write to a `--resume` file, an unknown or ambiguous `get collection --folder` name (up to 2 requests) and `get versions @r...` on a release with no master (the release, unless cached). A flag the noun does not take fails the same way (`--x does not apply to 'get noun'`), and the error lists what the noun takes: drop the flag. See [Which flags apply where](commands.md#which-flags-apply-where).

## Collector profile

A `profile` command fails (exit 1) when the user's file cannot be located, read or created. The message says how to recover: relay it, and never take it for `No collector profile.`, which is exit 0 ([profile](commands.md#profile)).

## Exit 1 with no message after `| head`

The reader closed the pipe early; the CLI stops quietly. Nothing failed: rerun without the pipe, or with `--limit`, if you need the full output.
