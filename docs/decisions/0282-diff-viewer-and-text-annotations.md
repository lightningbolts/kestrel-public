# 0282 The version comparison reads like a code review, and workspaces can note any change

- Date: 2026-11-27
- Task: K-194

## Context

The owner asked that a reader can compare any two versions of a bill (introduced, substitute, engrossed, enrolled), that the comparison feel like GitHub's diff in Kestrel's own look, that workspaces can leave notes on the text, and that the public view stay plain to use.

Before this, the comparison was one table of changes. Any pair could already be asked for on the public page (decision 0221), but the From and To menus named versions without dates, a scanned version was left out without saying why, and a version with no text yet was not mentioned. Only neighbouring pairs are stored ahead (decision 0050); any other pair is a `diff_versions` job. Scanned versions are never compared (decision 0103). About 11% of versions have text today. Hunks carry `old_at` and `new_at` as `[page, line]` (decision 0010), or null for a version printed without line numbers (decisions 0077 and 0100). Hunks carry no section.

## Decision

- **Picking a pair.** From and To name each version with its date ("Substitute Bill, Feb 3, 2026"). A scanned version is marked "(scanned, cannot compare)". Versions with no text yet are named under the menus with links to their official text. A pair with no stored comparison waits for its job, with links to both official texts in the meantime. The workspace bill page now waits for the job the same way as the public page (decision 0221).
- **The view** (`components/DiffView.tsx`):
  - Two layouts, side by side (the default) and inline. A reader's choice is kept in the browser (`localStorage`, `kestrel:diff-layout`); it is a convenience, not a setting.
  - A toolbar that stays at the top while reading: the word counts, the layout switch, "Change N of M", Previous change and Next change, and J and K. The keys are taken before the page's own J and K list keys while the comparison is on screen, and never while typing, with a dialog open, or while the comparison's tab is hidden.
  - Each change is a block headed with its printed page and line in both versions, or "no line numbers".
  - An unchanged run of 16 words or more inside a change folds to the 4 words on each side of it, with a "Show N unchanged words" button. Without JavaScript the whole run shows. The worker stores 12 words of context at a change's ends and splits a change at an unchanged run over 24 words (`text/diff.py`), so a stored change holds no longer run, and the words between two stored changes are not stored at all. Expanding the text between changes, as GitHub does, needs the stored format to keep that range; that is a worker change left for later.
  - Added words sit on a pale ground of the "passed" green (`--ok` at 15%), underlined; removed words on a pale gray, struck through. Green here is a thin ground behind text, never a fill or a label, so it does not read as a bill's status. Party red and blue, navy, and amber are never used (AGENTS.md section 8); a test reads the CSS to keep it so.
  - On a phone the two sides stack, each labelled with its version.
- **Notes** (`app.text_annotations`, Drizzle migration 0019):
  - A note sits on one version: on the later version's added words, or the earlier one's removed words when a change only removes. It stores the printed page and line when the version prints them, and the words it sits on (`quote`, up to 300 characters) always. A version without line numbers is matched by its words. There is no section anchor, because hunks carry none.
  - A note shows on every comparison that shows its place, whichever pair is picked: on the change that starts at its printed line, or else on a change whose changed words on its version hold its quote (another pair can group an earlier edit into the same change, so that change starts on an earlier line). When the two versions have the same text, their notes are listed under the same-text message.
  - The comparison is keyed by its pair, so a note being written never carries over to another comparison. Notes on the two versions shown but at no change on screen are listed under "Notes elsewhere in these versions".
  - Owners, admins, editors, and viewers read them; client guests never do, and the public page never gets them. Editors add notes and delete their own; owners and admins delete any. There is no edit: a note is deleted and written again. Each add and delete is in the audit log.
  - Row-level security checks `app.memberships` through `app.role_in`, `app.can_edit`, and `app.can_manage`, and the data code also filters by the session's workspace (rules 15 and 16).

## Consequence

- Any pair a reader picks shows the same way, whether it was stored ahead or computed on request.
- A note placed by its words can match a different change with the same words in the same version. Notes are about a bill's text, so that is rare and harmless.
- When a version is reparsed and its line numbers move, a note keeps its old page and line and shows under "Notes elsewhere"; its quote still says what it was about.
- Deleting a bill version deletes its notes.
