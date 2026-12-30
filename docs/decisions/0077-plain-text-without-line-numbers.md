# 0077: Bill text from PDFs with no margin line numbers

## Context

The text job read a version's PDF only through its margin line numbers (spec section 16), and
failed any PDF without them for good. On 2026-11-23, 179 of the 180 dead text jobs in production
had that error: 154 were Oregon enrolled bills and resolutions, which Oregon prints with no line
numbers, and the rest were enrolled Congress bills. These versions had no text on Kestrel, though
their PDFs hold the full text. The owner asked for a plain-text fallback.

## Decision

- When the numbered reading finds no line, the job reads the PDF again with `extract_plain`:
  every non-blank line of each page in pypdf's layout mode. Paragraphs follow the numbered
  reading's rule: a line set right of the page's text column, or one after a blank line, starts a
  paragraph, and a line ending in a hyphen joins the next with no space. The last line of a page
  is dropped when it ends in "Page N" (the running footer), and dot leaders on signature lines
  become a space.
- A version read this way stores its text, page count, sections, diffs, and summary job as any
  other, and no `core.bill_version_line_maps` row. Its diff hunks and citations name no page and
  line (`old_at` and `new_at` are null, which the version diff already shows as no position).
  Kestrel never invents line numbers the document does not print. A line table left from an
  earlier PDF of the same version is deleted, so it cannot cite lines the new PDF lacks.
- Amendment drafting needs page and line, so a version with no line table is not offered for a
  new draft or a rebase, and the server refuses one.
- A PDF with no text layer (a scanned amendment) still fails for good, now with "the PDF has no
  text layer". Kestrel does no OCR. (Superseded by decision 0103: a scan is read by OCR.)
- The worker job `text-retry-dead` runs `text.backfill --retry-dead`: the text backfill, plus the
  versions whose last text job is dead, so those are queued again after a deploy. Versions never
  tried are queued too, as `text-backfill` would. The open-job index covers only pending and
  running jobs, so a dead job does not block the new one.

## Consequence

The 179 versions get their text once `text-retry-dead` runs after this deploys. No amendment
can be drafted against such a version. The recorded fixtures are in
`services/ingest/tests/fixtures/or_text/`.
