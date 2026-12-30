# 0103: OCR for scanned PDFs

## Context

Decision 0077 failed a PDF with no text layer for good and said "Kestrel does no OCR". That line
was a scope note, not a weighed choice: on 2026-11-23 only 1 of 180 dead text jobs was a scan.
After `text-retry-dead` ran on 2026-11-25, 13 Massachusetts versions were dead with "the PDF has
no text layer" (9 in the 193rd session, 4 in the 194th): letters and reports filed as bills,
printed, signed, and scanned. Their scans store pages as JPEG, CCITT fax, or JBIG2 images, and
one cuts each page into thin strips. These versions show no text on Kestrel. The owner asked for
OCR and approved Tesseract, Pillow, and pypdfium2.

OCR misreads characters (1 for l, a dropped comma). A diff between a scanned version and one with
a text layer would show those misreads as changes, the same kind of false change that sent
StatePulse's false alerts.

## Decision

- When a PDF has no margin numbers and no text layer, the text job renders each page with
  pypdfium2 at 300 dpi and reads it with the Tesseract program (`tesseract stdin stdout -l eng`).
  Rendering the page, not pulling its images out, reads every image format and the strip layout.
  Tesseract's blocks become paragraphs; a line ending in a hyphen joins the next with no space.
- `core.bill_versions.text_from_ocr` (migration 0022) marks text read this way. A new document
  for the version clears the mark with the text.
- OCR text has no line table, so it is never the base of an amendment draft (decision 0077).
- No diff is stored between an OCR version and any other version, a reader's request for one
  stores nothing, and no "what changed" summary is written for such a step. The version's plain
  summary is written as for any version. Text changes send no alert today, so no alert rule
  changes.
- The bill text page says above an OCR version's text that it was read from a scanned image by
  OCR and may contain misread characters, with the official text link. The list of versions marks
  a step with a scan on either side "Not compared (scan)", with no link, and "What changed" says
  why. The workspace page queues no comparison for such a step.
- A scan over 200 pages fails for good, and so does a scan where OCR reads no text. A host with no
  Tesseract fails the attempt, not the version, so the job is retried once the program is there.
- Tesseract runs as a program, so it is not a Python dependency. The worker server installs it
  in `infra/worker/bootstrap.sh`. The archbox, which runs both CI and text workers, has the
  `tesseract` and `tesseract-data-eng` packages, and CI checks for them before the tests.

## Consequence

The 13 Massachusetts versions get their text once this deploys, Tesseract is on the hosts that
run text jobs, and `text-retry-dead` runs. pypdfium2 (Apache-2.0 or BSD-3-Clause) adds about
3 MB to the worker's environment, which the owner approved. The recorded fixtures are
`services/ingest/tests/fixtures/ma_scan_text/` (HD6027 and HD5236 of the 194th session), fetched
once from malegislature.gov on 2026-11-25 with the fixture-recording User-Agent.
