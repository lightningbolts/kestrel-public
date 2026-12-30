# 0091: Bill text from HTML pages and Word files

## Context

The text job read only PDFs, and failed any other answer for good with "no text extractor".
Several states publish some or all of their versions only as an HTML page or a Word file, so
those versions had no text on Kestrel. In the Open States dump (2026-11), the versions with no
PDF link include, for recent sessions: South Carolina 10,501 (2025-26; every version is an
HTML page, and the current one also a .docx), Minnesota 11,800 (94th Legislature, the
revisor's version pages), Puerto Rico 7,613 .docx and 3,747 .doc, Virginia 2,544 (`lis.blob.core.windows.net` HTML files,
mostly floor and committee amendments), and West Virginia 2,443 (`bills_text.cfm` pages and
amendment .htm files). California lists one more link per bill, its `billNavClient.xhtml` bill
page, as a version.

## Decision

- The bytes pick the reader, not the listed media type: `%PDF-` is a PDF, a zip with
  `word/document.xml` is a .docx, a compound file is a .doc, and anything starting with `<` is
  HTML. Each reader is in `kestrel_ingest.text.documents` and uses only the standard library: no
  new dependency.
- HTML: the text comes from the page's bill text element when Kestrel knows one: Minnesota's
  `div#document`, or a Word export's `div.WordSection1` (and 2, 3, ...), which is how South
  Carolina and West Virginia's amendment files are made. South Carolina's bill page puts its
  status sheet and action history in a `statusCoverSheet` div, which is left out. A bare
  fragment with no `<html>` or `<body>` tag (Virginia) is all text. A full page with no known
  element reads as no text and fails for good, so a site's menus are never stored as a bill.
  Minnesota's column of printed line numbers and its screen-reader labels ("new text begin")
  are dropped. Each paragraph-level element is one paragraph. Stricken and inserted text both
  stay, as they do in a printed PDF.
- .docx: each `w:p` of the main document is a paragraph, led by its automatic number from
  `word/numbering.xml` (Puerto Rico's clauses "A." to "HH." exist only there). Text a tracked
  change deletes is left out, and a text box is read once. Headers, footers, and footnotes are
  not read.
- .doc: a small reader of the compound file format finds the WordDocument and table streams,
  and the piece table gives the main document text; a field shows its result, not its code. A
  .doc's automatic numbers live in list tables this reader does not read, so they are missing.
  An encrypted .doc fails for good.
- The section splitter also takes `Section 1.` as a heading: Minnesota heads its first section
  that way and the rest `Sec. 2.`. A code section a bill quotes (`Section 33-31-1709.`) is not
  one.
- A version read this way stores its text, sections, diffs, and summary jobs as any other, with
  a null page count and no `core.bill_version_line_maps` row, exactly as decision 0077 does for
  a PDF with no margin numbers. It is not offered for amendment drafting. Minnesota's page marks
  its printed page and line in `id="pl.1.8"` anchors; this decision does not read them, and
  never invents a line number.
- An HTML answer for a version whose listed media type is a PDF or a Word file is an error page
  (a moved file, a sign-in page) and fails for good.
- California's `billNavClient.xhtml` is a bill page, not a version's text, and leginfo answers
  our requests for it with a Cloudflare challenge (HTTP 403, recorded in
  `services/ingest/tests/fixtures/plain_text/`). The job fails such a URL for good without a
  fetch. A challenge from any other host fails the attempt on its HTTP status before any reader
  sees the page, so its words are never stored.
- No West Virginia fixture is recorded: `www.wvlegislature.gov` did not answer from the Mac, the
  archbox, or the worker server on 2026-11-24. Its amendment `.htm` files are Word exports and
  read as above; its `bills_text.cfm` pages fail for good until a recorded fixture shows where
  their text sits.

## Consequence

After this deploys, `text-retry-dead` queues the dead versions again, and the South Carolina,
Minnesota, Virginia, and Puerto Rico versions get their text. West Virginia's `bills_text.cfm`
versions and California's bill pages stay without text. The fixtures and their snapshots are in
`services/ingest/tests/fixtures/plain_text/`.
