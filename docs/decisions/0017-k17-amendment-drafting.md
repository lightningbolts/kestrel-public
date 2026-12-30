# 0017 Amendment drafting

- Date: 2026-11-20
- Task: K-17

## Context

K-17 builds amendment drafting (spec section 16; design spec section 8). A firm edits a bill
version's text and Kestrel writes the strike-and-insert lines with page and line numbers from the
printed bill. The schema already had `app.amendment_drafts`, `app.draft_revisions`,
`app.draft_comments`, and `core.bill_version_sections`, with row-level security, but nothing wrote
the sections. Several points in the spec were silent or did not fit our rules.

## Decision

1. **Sections are split by the text worker, and written by the committer.** `text/sections.py`
   splits the clean text at each `Sec. N.` and `NEW SECTION. Sec. N.` heading. The title paragraph
   ("AN ACT ...") is section 0, so title amendments work; the enacting clause belongs to no section.
   Each section records its `char_start` in the clean text, which is how a change in a section maps
   to `core.bill_version_lines`. The insert lives in `pipeline/commit.py` (decision 0008), and
   `tests/test_single_writer.py` now lists `bill_version_sections`. The writer leaves rows alone when
   nothing changed, so section ids, which drafts key on, stay stable across reruns. Versions whose
   text was fetched before K-17 get sections from the stored text the next time the text job runs,
   with no new fetch.
2. **The diff is our own code, not diff-match-patch.** Spec step 2 names diff-match-patch above
   2,000 tokens. `lib/amend/diff.ts` implements Myers' algorithm for that case (as decision 0010 did
   for the worker), so the browser bundle gains no dependency. A test runs both paths.
3. **Changes cover whole words.** An amendment strikes "(10)", never the "1" inside it, so a change
   widens to whole words, to a closing parenthesis when it struck an opening one, and to a closing
   quote mark. Words shared at both ends of a merged change are trimmed back out. Changes only in
   spacing are not changes. A pure insertion slides left over repeated words, so "insert" lands
   after the first copy, where a person would expect it.
4. **The anchor grows until it is unique.** The spec says the anchor is the two words before the
   change. When those two words appear earlier on the same line, or the change follows the line
   start, the anchor grows (up to six words) until the first match is the right one. The line cited
   is the line holding the anchor's last character, the Code Reviser's habit. A change with nothing
   before it in its paragraph uses `before "<next two words>"`. A strike of more than 12 words, or
   one that crosses lines, uses the long form: `On page P, beginning on line L, after "...", strike
   all material through "..." on line M` (or `on page Q, line M`). The title is cited as
   `line N of the title`. An insertion with a paragraph break uses `insert the following:` and the
   quoted text on its own line.
5. **The Done-when check runs on the recorded HB 1128 PDFs, in two halves.** The Python test
   `tests/text/test_sections.py` checks every expected line in `amendment_cases.json` against
   pypdf's plain text of the printed PDF (page, margin line number, and the words on that line).
   The TypeScript test `test/amendment-lines.test.ts` checks that the generator writes exactly
   those lines from `bases.json`, which the Python test keeps equal to what the worker stores.
6. **The optimistic lock is per section, on the text.** The spec names `updated_at` as the lock.
   A whole-draft timestamp would refuse a save when someone edited a different section, so the
   editor sends the section text it last loaded or saved; the server locks the row and refuses only
   when that section's stored text is neither that nor the new text. `updated_at` still moves on
   every save. A refused save shows the other person's text with "Keep mine" and "Use theirs".
7. **Rebase matches sections by heading.** Each change replays where its struck text, with 40,
   then 20, then 10 characters of context on each side, appears exactly once in the new section.
   A change that does not fit is returned and written as a draft comment, so a person can find it
   later. The draft moves to the new version either way.
8. **Drafting is a Firm feature.** Spec section 11 puts amendment drafting in the Firm tier. Other
   plans can read drafts they already have but cannot start or change one. Editors and admins
   write, viewers read, and a client guest sees a draft only when it is shared with their client;
   the policy enforces this and `lib/data/drafts.ts` filters the same way. Moving a shared draft to
   another client sets it back to "In review".
9. **"Who could offer it" lists sponsors for now.** The spec also lists members who changed sides
   (section 15) and the committee that has the bill next. Both need K-15's vote and committee
   views, so for now the aside shows the prime sponsor and cosponsors from `core.bill_sponsors`.
10. **Word export waits for the report renderer.** Export must run as a worker job (AGENTS.md
    rule 24), and the worker cannot read `app` tables, so the job would carry the lines in its
    payload and needs somewhere to hand back a file. That is the K-16 report pipeline. python-docx
    needs lxml, which is over 1 MB, so the export will write the DOCX parts with the standard
    library's `zipfile` when K-16 lands. The page has a Copy button for the lines in the meantime.
11. **No language model help.** The spec does not call for one, so no route uses a model.

## Consequence

- No schema change was needed. The text worker writes `core.bill_version_sections`, and the
  ingest role still cannot read drafts.
- The draft page computes the redline and the lines in the browser on every keystroke, from the
  base text and line table it loads once; the server never diffs on a page load.
- K-15 should add changed-sides members and the next committee to "Who could offer it". K-16
  should add the Word export job. Live co-editing (Yjs) is still later work.
