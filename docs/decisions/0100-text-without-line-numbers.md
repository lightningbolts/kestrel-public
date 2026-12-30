# 0100: Text for prints without line numbers

## Context

In production, 25 Congress versions have a dead `fetch_text` job with the error "the PDF has no
margin line numbers": enrolled bills, which govinfo prints with no line numbers, and engrossed
House resolutions such as H.Res. 1650 (119th). Those versions store no text, so the public text
page shows only a link to the official text, and "What changed" has nothing to compare.

Decision 0077 already reads such a PDF as plain text with no line table, and the job no longer
raises that error. The dead jobs date from before that reading, and a dead job is not tried again
until `text.backfill --retry-dead` runs. Reading the recorded H.Res. 1650 print with the 0077
reading also showed two faults in Congress prints: the page number printed atop page 2 ("2") was
kept as text, in the middle of a hyphenated word ("Fi- / 2 nancial"), and the print footer
("•HRES 1650 EH") was kept as the last paragraph.

## Decision

- A PDF with no margin line numbers stores its text, page count, sections, the diffs from and to
  its neighbours, and its summary jobs, and no row in `core.bill_version_line_maps` (so no
  `core.bill_version_lines`), as decision 0077 says. Diff hunks name no page and line on its side
  (`old_at` or `new_at` is null). Kestrel never invents line numbers.
- In the plain reading, a page's first line is dropped when it is only the page's number, and its
  last line is dropped when it is a Government Publishing Office print footer (a bullet, the bill
  type, number, and version code). A page's first line continues the last page's paragraph
  unless it is indented or follows a blank line, as in the numbered reading. Oregon's recorded
  prints read exactly as before.
- A PDF with no text layer (a scan) still fails for good with "the PDF has no text layer".
- The web app needs no change. Its readers already treat a version with text and no lines this
  way: `draftableVersions` and `createDraft` in `apps/web/lib/data/drafts.ts` require printed
  lines, `VersionDiff` shows no position for a null `old_at` or `new_at`, and the public text page
  reads sections only. `pageCount` is the PDF's page count, not a line number.
- After this deploys, the worker job `text-retry-dead` (`python -m kestrel_ingest.text.backfill
  --retry-dead`) queues the dead versions again. The old dead job stays as history.

## Consequence

The 25 Congress versions, and any other version whose text job died for want of line numbers,
get their text once `text-retry-dead` runs. None of them can be the base of an amendment draft.
The recorded fixture is `services/ingest/tests/fixtures/govinfo_text/119hres1650/`, fetched once
from govinfo on 2026-11-25 with the fixture-recording User-Agent. Versions already stored from
the 0077 reading keep their text until their PDF changes.
