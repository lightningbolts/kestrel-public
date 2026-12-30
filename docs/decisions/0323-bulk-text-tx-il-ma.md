# 0323 Bulk version text for Texas, Illinois and Massachusetts

- Date: 2026-11-29
- Task: K-248
- Builds on: decisions 0230 (the Texas FTP site), 0281 and 0313 (the text fleet and its batch
  writer), 0314 (robots.txt), and 0091 (page counts).

## Context

The text fleet reads each version's file from the URL the version row holds, one `fetch_text` job
at a time, paced per host. Three legislatures publish the same text in bulk, in a place Kestrel can
list:

- **Texas.** The Texas Legislative Council's FTP site holds every printed PDF at
  `/bills/<session>/billtext/pdf/<type>/<group>/HB01200I.pdf`, byte for byte the file the version's
  `capitol.texas.gov/tlodocs/...` URL serves. Its acceptable-use notice asks data users to read the
  FTP site.
- **Illinois.** `ftp.ilga.gov` (an HTTPS file repository) holds each version as HTML at
  `/Legislation/<assembly>/<type>/10400HB1016ham001.htm`, the same document the version's
  `ilga.gov/documents/legislation/.../PDF/10400HB1016ham001.pdf` URL names. robots.txt asks for 10
  seconds between requests on both hosts.
- **Massachusetts.** The General Court's keyless API returns each document with its text
  (`DocumentText`), title and emergency preamble, for the bill whose PDF the version row links.

## Decision

1. **One shared path, `text/bulk.py`.** A state module lists its source and fetches files; the
   shared module reads the jurisdiction's live versions, keys each by the bulk file its own URL
   names, stores every payload raw before parsing (rule 3), writes text with the fleet's
   `publish_texts` in batches of 25, and marks the versions' pending or dead `fetch_text` jobs done
   with a note naming the source. Sections, line maps, diffs and follow-up jobs are the fleet's.
   Nothing records an event (rules 5 and 26), and the first run of each source is a backfill run.
2. **Matching is by the version's own URL, checked by rule 6.** The key is the session or
   assembly and the file name from the URL. The bill's type and number must also equal the file
   name's; a file that disagrees is counted (`identity_mismatch`) and never written. An Illinois
   "latest version" link (`...lv.pdf`) names no document and matches nothing.
3. **What is fetched.** A version with no text, always. A version with text only when the
   listing shows its file's time or size changed since the listing last seen; its text is then
   replaced if it differs, and the same text writes nothing (rule 4). The listed time and size of
   each file read are kept in a new table, `ingest.bulk_text_files` (source, path, marker), since
   a cursor holding every Texas file would be megabytes. A file first seen after its version
   already has text (the fleet read the same file) only has its marker remembered.
4. **Texas** keeps one FTP login and one command a second. A run lists the session's type
   folders, then each group folder that changed, holds a version with no text, or, once a day for
   the two newest sessions, every group. Files are read with RETR only (no MDTM: the LIST line
   already gave the time). `FtpSession.dir_lines` (K-249) returns the LIST lines. A timed-out data
   connection is retried once on a new login, as a dropped login already was: a sampling run
   against the site lost a whole run to one such timeout.
5. **Illinois** reads the HTML, not the PDF, because the repository has no PDFs. `read_html`
   rebuilds the PDF's page and margin line table from the HTML's page tables and numbered rows:
   a bill's synopsis cover is the PDF's page 1, so its numbered pages start at 2, and an
   amendment's start at 1. On the recorded fixtures every (page, line, text) triple and the page
   count equal `pdf_lines.extract` of the PDF, and the words are the same. Only the line breaks
   inside a paragraph differ (the HTML marks indents; the PDF reading breaks at its double
   spacing), and diffs treat whitespace as equal. The newest assembly is listed every run; an
   older one only while one of its versions has no text. `PoliteClient` keeps the 10-second
   Crawl-delay.
6. **Massachusetts** reads one document a second, only for versions with no text, since a bill
   is printed once and the API gives no change date. The text is the title, the emergency
   preamble when there is one, and the bill, one paragraph a line. A document with no text (a
   report, or a docket not yet printed) is remembered and asked again after 7 days; its job stays
   with the fleet, which reads the PDF.
7. **A file no reader can read** is remembered with its marker and not tried again until it
   changes, and its version's job stays with the fleet. A failed write is tried again next run.
8. **Schedule.** Each source runs hourly on its own lock (Texas at :12, Illinois at :27,
   Massachusetts at :47) and stops at 55 minutes, so a backfill continues over several runs.

## Consequences

- The fleet no longer reads these states' version files one bill page at a time where the bulk
  source has them; the fleet still fetches the rest (Texas versions with no TLC file, Illinois
  public act PDFs, Massachusetts reports), and any version a bulk run has not reached yet.
- A version filled from Illinois HTML has the same page and line citations as one read from its
  PDF, so the amendment drafter and diffs line up across the two.
- K-249 built a similar listing reader (`text/listings.py`) at the same time for Washington,
  Hawaii, Connecticut and Michigan. Both use `FtpSession.dir_lines`; the two readers can be merged
  into one module later.
