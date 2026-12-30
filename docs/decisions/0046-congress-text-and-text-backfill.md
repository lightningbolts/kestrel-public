# 0046 Congress bill text from govinfo, and a backfill queue for stored versions

- Date: 2026-11-22
- Task: follows K-12 (bill text) and K-07 (Congress)

## Context

The owner asked whether Kestrel stores the full text of every bill and the diffs between
versions. It did not:

1. Production held 3,418 Washington versions and none had text. The normalizer queues a
   `fetch_text` job only on a live run (decision 0008), and every stored version came from a
   backfill, so no job was ever queued.
2. The Congress reader wrote no versions at all, so Congress bills had no text to fetch.
3. The text worker cron had no lock. A long queue could start a second worker every five
   minutes and double the request rate to the source (rule 12).

## Decision

- **Congress versions come from BILLSTATUS.** Each `textVersions` item links to a govinfo
  `BILLS-<congress><type><number><version>` package. The reader keeps one version per package,
  labels it with the print's `type` (for example "Introduced in House"), dates it in
  America/New_York, and points it at the package PDF,
  `https://www.govinfo.gov/content/pkg/<package>/pdf/<package>.pdf`. govinfo's robots.txt allows
  `/content/`, and the files need no key (rule 1). Versions are ordered by date, oldest first,
  with undated prints last.
- **The PDF reader handles the govinfo layout.** Congress prints are centered, so the margin
  numbers sit 30 or more spaces in. The line pattern now allows any indent. A line starts a new
  paragraph when it is indented two or more columns past the text column, follows a gap in the
  numbering, or starts with `SEC.` or `SECTION` and a number. Otherwise it joins the line before
  it with a space, or with nothing after a trailing hyphen. All five Washington fixtures give
  the same output as before.
- **Congress sections.** The section splitter also starts a section at a line that begins
  `SECTION 1.` or `SEC. 2.`, so a Congress print can be the base of an amendment draft. The
  title is on the unnumbered cover, so a Congress version has no section 0. A heading quoted in
  text that a bill inserts starts with a quotation mark and is not split out.
- **Prints without line numbers go dead.** Enrolled bills and some engrossed resolutions have no
  margin numbers. Their `fetch_text` job fails as permanent with "no margin line numbers", as a
  Washington PDF without them already did. Extracting such text without line numbers is a later
  decision.
- **A text backfill queues the missing fetches.** `python -m kestrel_ingest.text.backfill
  [--jurisdiction wa|us] [--limit N] [--retry-dead] [--dry-run]` queues one `fetch_text` job for
  each stored, not removed version that has no text, no pending or running job, and no dead job
  (unless `--retry-dead`). Newest versions go first. The jobs use priority 8, after live work
  (default 5) and alert matching (2), and the usual `fetch_text:<version id>` dedupe key. A
  `fetch_text` job writes text, lines, sections, and diffs but no events, so the backfill sends
  no alerts (rule 5).
- **One text worker at a time.** The text worker cron runs under
  `flock -n /tmp/kestrel-text.lock`.
- **One request per second per host across processes.** The text worker and the BILLSTATUS
  poller both fetch from www.govinfo.gov under different cron locks, and each process spaced
  only its own requests. `PoliteClient` now also takes an exclusive lock on a per-host file in
  `KESTREL_RATE_DIR` (default `/tmp/kestrel-rate`), which holds the time of the last request
  any process sent to that host. If the directory cannot be used, the client falls back to its
  own spacing.

## Deploy

Adding versions to Congress bills that already exist would, in a live BILLSTATUS run, record a
`version.added` event for every old print. So on the worker:

1. Hold `/tmp/kestrel-billstatus.lock` before the deploy, so the live cron skips.
2. Re-import with `python -m kestrel_ingest.backfill billstatus --congress 118 119`, a backfill
   run, which writes the versions with no events.
3. Release the lock.
4. Queue text with `python -m kestrel_ingest.text.backfill --jurisdiction us`, then `wa`.

Open States states are not queued yet. Their version links point at each state's own site, in
HTML or PDF, and most have no margin numbers.

## Consequence

- Congress and Washington bills get full text, numbered lines, and diffs between versions as
  the queue drains, at one request per second per host.
- Enrolled Congress prints and other unnumbered PDFs stay without text, and their dead jobs show
  why.
- Version ordinals for Congress follow print dates. A later BILLSTATUS file that drops a print
  marks that version removed, as for any other source.
