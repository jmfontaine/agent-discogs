# Reading Many Refs

For a list of refs too long for one minute or one tool call, or an interrupted run to finish. It works for `tracks`, `price` and every `get` noun that takes refs. Plan by requests: refs × the noun's cost, 1 for most, 2 for `stats`, 3 for `price` ([the others](commands.md#request-costs)), a cached response free. `run.jsonl` is a new file:

```bash
agent-discogs --wait get stats @r847868 @r352665 @r847868 --jsonl --progress --resume run.jsonl --max-requests 60
```

`--max-requests`: about 60 per minute of a tool-call time limit; without a limit, leave it out. `--wait` is optional and paces one command only: at a `⚠` footer, pause before the next command even with it. `--progress` reports each ref on stderr as it ends. To finish a run that was interrupted, by you or by anyone, give the command it began with: the first line of its file holds the `noun`, the `refs` in order and the `options`. Keep the same account, and change no option but `--max-requests`, `--progress` and the global flags other than `--cached`, `--fresh` and `--max-age`. The file is not for keeping: `--ref responsible-use` before you build up prices in it. A file takes one command at a time: if it is `in use`, wait or pass another file.

1. **Check the shape** before giving any output to an input:

   | Output | Meaning |
   |---|---|
   | Exit 2, no stdout, `Error: No such option ...` on stderr | A usage error: nothing ran. Fix the command line. |
   | One `{"error":{...}}` with no `kind` | The command failed, not its first ref: an option the noun does not take, say. Fix it before going on; keep any records before it. |
   | `"kind":"result"` or `"error"` | The final record of input `position`. An `error` did not stop the inputs after it. |
   | `"kind":"incomplete"` | Input `position` is unfinished: the cap (`max_requests`: no later input was read), Ctrl-C (`interrupted`, exit 130) or another `stop_reason` (step 2). |

2. **Repeat the same command** until stderr says `nothing left to run`. Never judge progress by the number of lines. After `max_requests`, the same cap reads further, even at the same input, while what was read is cached (6h). Under `--fresh`, past that or past `--max-age`, a command that finished no input needs a higher cap; if you cannot raise it, stop and report the rest unfinished. Before the next run, a `rate_limited` needs its `retry_after` (~60s without one), a `cache_miss` a command that caches the row, and a `listing_changed` `agent-discogs cache clear` (a run under `--cached`: then the same command once without `--cached` and `--resume`, to cache the list again).
3. **Read `run.jsonl`** by `position`, never by `ref`, which can repeat: its `result` and `error` lines are the answer, in any order, its `incomplete` ones are not.
4. **Failed inputs.** Leave `run.jsonl` as it is. This makes a new, private copy without the failures a retry may fix, and prints its name:

   ```bash
   copy=$(mktemp retry.XXXXXX) && jq -rR 'select((fromjson? // {}).error // {} | if has("retryable") then .retryable else (.status | tostring | startswith("5")) or (.code | IN("rate_limited", "bad_response", "connection_error")) and (.hint | test("will not help|No credentials") | not) end | not)' run.jsonl > "$copy" && echo "$copy"
   ```

   Wait the longest `retry_after` (~60s if a `rate_limited` has none), then do step 2 with `--resume <copy>`: only those positions run. Once: never copy the copy. For the failures it keeps, correct the ref or the cause, then run that ref on its own.

Plain `--json` prints only once every ref is done, so an interruption loses it all. Several refs give a list in input order (`{"ref","error"}` for a failure, the stop last); one ref gives its document alone, and its failure looks like the command's.

`--resume` finishes a list of refs; the `--after` cursor of a `Continue scan:` reads on in one listing.
