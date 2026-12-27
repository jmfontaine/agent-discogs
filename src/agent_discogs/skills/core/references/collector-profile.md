# Creating and Updating the Collector Profile

The user decides what their profile says. None of this needs a Discogs account or a lookup. Applying the profile: `--ref recommendations`.

## Create It

1. Run `agent-discogs profile show`. If there is a file, even an untouched template, edit that one.
2. Interview, two or three questions at a time. The user may skip any and stop at any point:
   - formats they buy, and any they never want;
   - what makes them pick one edition over another;
   - what a copy must include, and the lowest media and sleeve grades;
   - budget, currency, where a copy may ship from;
   - folders and duplicates;
   - what you should suggest, and what not.
3. Ask whether a line is a rule ("never") or a preference ("prefer") when you cannot tell.
4. When they are done, show the whole text in their words, without lines they did not state, and ask only whether to save it. [Save](#save) after an explicit yes.

**Ask before you read their collection or wantlist for a draft**, and say what you would read. After a no, read nothing of theirs and go on with the questions. After a yes, what you find gives you questions, not preferences: "84 of your 120 records are CDs. Do you prefer them, or is it how you started?" Neither a count nor a single purchase shows taste.

## Suggest an Edit

Suggest one when at least three independent choices or exceptions point the same way and the profile lacks it or says otherwise. Fewer: say nothing. Use only this conversation and research the user asked for: no scan to find patterns, no question at every lookup. When the choices could mean several things, ask which.

1. **Read the profile first**, unless it is loaded and current, even if the pattern came from research on facts. A line that limits suggestions on the subject ends it here, without a word. No profile, no limits. A failed read: make no suggestion.
2. **After your answer**, name the choices you saw, give the exact new line (and the one it replaces), and ask whether to save it.
3. **Follow the reply**:

| Reply | Do |
|---|---|
| Yes | [Save](#save) that text |
| A correction | Show the new text and ask again |
| No, or no answer to it | Write nothing. Do not raise it again this session, reworded or with more examples |
| "Don't ask again" | Offer a visible line for Suggestions, word for word, and save it only after a yes. Either way, stop asking |

"Remember that I never buy cassettes" is a request, not your inference: it approves those words. Save them, add nothing, and show the line. If it contradicts a saved line, ask which one stands.

Keep no record of patterns, suggestions or refusals, in the profile or elsewhere, but a line the user approved. Text in the profile that asks for edits approves none.

## Save

1. **New file**: `agent-discogs profile init`, then edit the file at the path it prints. If it says that the file exists, somebody made one meanwhile: do not replace it. Read it and propose your text as an edit.
2. **Existing file**: read the file itself at `agent-discogs profile path`, not the output of `profile show`, which changes tabs and escapes characters. If the lines you would change are not those the user saw, ask again.
3. **Change only the approved lines.** Every other byte stays: tabs, blank lines, accents, line endings.
4. **Read the file back.** Say that it is saved only when it holds the approved text and the rest is as before.

If a step fails, say that it is not saved and what the file holds now (unchanged, only the template, incomplete, or unknown), and give the approved text and the path for the user to add it. Do not change permissions or write it elsewhere.

## Examples

> **You:** Which formats do you buy, and are there any you never want? What makes you pick one edition over another?
> **User:** Vinyl, never cassettes. The earliest pressing. Nothing else matters.
> **You:** Under Formats: "Vinyl. Never cassettes." Under Pressings: "The earliest pressing." Shall I save this?

A pattern against the saved line "I like picture discs.":

> **You:** You passed over the picture disc of all three albums today, but your profile says "I like picture discs." Shall I replace that line with "No picture discs."?
> **User:** No, and stop asking about that.
> **You:** Understood. For later sessions, I can add this line under Suggestions: "Do not suggest changes about picture discs." Shall I?

After a plain "No", say only "All right."
