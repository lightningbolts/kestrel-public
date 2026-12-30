# 0112 Washington fiscal notes from OFM

- Date: 2026-11-25
- Task: K-94

## Context

Spec section 18 lists fiscal notes per bill version (agency, cost by biennium and fund, FTEs, local impact, a link to the OFM note), from the Office of Financial Management's fiscal note system, in `core.fiscal_notes`. The acceptance test: the parsed amounts match the PDF for 20 sampled notes, and a note that does not parse shows as "Not parsed" with its link. Nothing wrote the table yet, and the source table in spec section 1 had never been used.

The owner approved this source (and the CSI testimony source) on 2026-11-26: "Approve both". Rule 1 holds: the source is official, free and keyless.

## Decision

### The source

- **Host:** `https://fnspublic.ofm.wa.gov`. It has no robots.txt (404), so every path is allowed (rule 12). Reads go through `PoliteClient`: the Kestrel User-Agent (rule 13), the robots.txt check, and 1 request per second per host with the shared pacing.
- **The list** is the search page's own data call: one POST to `/fnspublicsearch/dosearch` with the form `SessionYear=<code>&BillNumber=&BillTitle=&RequestType=bill`, where the code is `(start year - 1887) / 2` (69 for 2025-26). With no number and no title, the answer is JSON with every bill package of the biennium: 5,728 rows, 1.9 MB, for 2025-26. A GET answers 302, so the stored `ingest.raw_objects` URL is the search URL with the form in the fragment (`.../dosearch#SessionYear=69&RequestType=bill`), which is never sent: one URL per biennium, and the row says what was asked.
- **A package** is one PDF, `/FNSPublicSearch/GetPDF?packageID=<id>`, with OFM's summary pages and then each agency's note. OFM publishes a Partial package while agencies answer, a Final one when all have, and Revised ones after, each under a new packageId, so a package never changes once listed.
- **Each row** gives the bill (`BillId`: "ESHB 1878", "1001 HB"), the version costed by its substitute, engrossed and passed-legislature notations, an amendment or proposed substitute's draft name, a Partial/Final/Revised status, a title, and a publish time. The version is written in the Legislature's document-name form (`1878-S.E`, `1102-S2`, `6355-S.PL`; PL drops the E), the `source_version_key` the Washington fast adapter stores, so a note finds its version. A note on a proposed substitute (`ProposedFlag` Y) links to the bill and no version.

### Tables (Alembic 0025)

- **`core.fiscal_note_packages`**, one row per package, keyed by OFM's packageId: bill, version (nullable), version key, proposed, amendment, status (`partial`, `final`, `revised`, text with a CHECK, rule 27), title, `published_on` (a `date` in Pacific time, rule 7; OFM's time of day is not stored), source URL, `content_hash`, `first_seen_at`, `changed_at`, `removed_at`, `parse_status` (`pending`, `parsed`, `needs_review`, `failed`), `parsed_at`, the PDF's raw object, the list's raw object, and the last run.
- **`core.fiscal_notes`** gains `package_id`, `page`, `agency_code`, `form` (`state`, `judicial`, `revenue`, `local`) and `impact` (`none`, `indeterminate`, `estimated`). Its key becomes (`package_id`, `page`): a Partial and a Final package for one version can come out on one day, and one package can hold two notes from one agency (two Department of Transportation notes in package 74215), so the old key (bill, version, agency, date) could not hold real data. No writer had filled the table, so the old key is dropped.
- `amounts` is `{"2025-27": {"General Fund-State 001-1": 251141}, ...}`: whole dollars by biennium and account, with the account as printed. `fte` is the first biennium's FTE staff years. `source_url` is the package URL with `#page=N`.
- Only `kestrel_ingest.fiscal.store` writes either table (rule 2; a test checks the source tree). The web role reads them.

### Change detection and events

- `content_hash` is SHA-256 of the listed fields (bill, version, version key, proposed, amendment, status, title, publish date, URL) as canonical JSON. A listed package whose hash matches writes nothing (rule 4). A package's notes are replaced only when the parse differs, so a re-parse that finds the same notes writes nothing.
- A package that leaves a complete list (one with no row errors) gets `removed_at`; it is cleared if the package comes back.
- **Events (rule 26).** A package that appears on a later read is one `fiscal_note.added` event on its bill, through `pipeline.commit.record_fiscal_note_added` (dedupe key `ofm-fiscal-note:<packageId>`), which also queues its match and cache jobs. The event says the package's status, version, amendment, title and URL; the alert reads "Final fiscal note published", "... on amendment AMH CS H2077.1", or "... on a proposed substitute".
- **Backfill silence (rule 5).** The first read of a biennium is an `ingest.runs` row of kind `backfill` and writes no events. Its day is kept in `ingest.cursors` (`{"bienniums": {"2025-26": {"first_read_on": ...}}}`). On a later read, a new package published before that day, or more than 3 days before the run, is history and writes no event: such a package was found late (say, its bill was stored late), not published now. An empty first read (2027-28 before its session) still counts, so the biennium's first real notes do alert.

### Parsing the PDF

- With pypdfium2 (already a dependency), from each character's box: words and lines by position, each amount assigned to the column whose right edge is nearest its own. The text order of the PDF is not used, because it scatters a table's cells.
- Agency notes are found by their page title: Individual State Agency Fiscal Note (FNS063), Judicial Impact Fiscal Note (FNS061), Department of Revenue Fiscal Note (FNS062), and Local Government Fiscal Note (FNS060). The multiple agency summary, the ten-year tax analyses (FNS066 and FNS067) and the narrative pages are skipped.
- The state, court and revenue notes read the "Estimated (Operating) Expenditures from" table: accounts by biennium, FTE staff years, and the Total row. On a court note only the state table is read; any amount in its county or city tables sets `local_impact`. Cash receipts and capital budget impact are not read.
- `impact` is `estimated` when an amount is not zero, `indeterminate` when the note says the cost is indeterminate, and `none` for the No Fiscal Impact box, NONE, or a table of zeros.
- **A table is trusted only when it adds up:** each row's two fiscal years equal its first biennium, and the accounts sum to the Total in every column. A note that does not add up, has no agency, or cannot be read is `needs_review`. A local government note prints its amounts as prose with no fixed table, so one that prints amounts is `needs_review` and only its `local_impact` is read. A package PDF that cannot be opened, or holds no agency note, or answers 404, is `failed`. The bill page shows `needs_review`, `failed` and `pending` notes as "Not parsed" with the link (spec section 18).
- **Checked on 37 real packages** (17 picked for their forms and 20 at random from the 2025-26 list): 135 of 140 agency notes parse and add up, and the values of the picked ones were compared by hand with the PDF's text; the 5 left are local government notes with printed amounts, marked `needs_review`.

### Running it

- `python -m kestrel_ingest.fiscal.live` reads the current biennium (and the one before it for the first 90 days of a new one): one POST for the list, stored with its raw object before parsing (rule 3), then up to `--pdf-limit` (default 300) PDFs not yet read, newest first, each stored before it is parsed. `--biennium` names others. `--reparse N` re-parses the N newest stored PDFs from object storage, with no fetch, after a parser fix.
- The PDFs and parsing run on the worker server, not in a web request (rule 24). The cron runs it daily at 12:23 UTC under `/tmp/kestrel-fiscal.lock`. The worker-job workflow gets `fiscal-start` (a detached `--pdf-limit 10000` under the same lock, for the first read: about 5,700 PDFs, around 2 GB, a few hours at 1 request per second) and `fiscal-status`. A freshness target of 2 days, all year, puts the adapter `wa-ofm-fiscal-notes` on the health page.
- Fixtures (rule 14), recorded once with `python -m kestrel_ingest.fiscal.record`: the 2025-26 list and five package PDFs, gzipped.

## Consequence

- Washington bills get fiscal notes per package, with "Not parsed" for the ones that do not add up; the fiscal roll-up (B5) can count those as "not parsed", never as zero.
- The bill page panel is a separate web change: read the newest package per version (and per amendment) from `core.fiscal_note_packages`, and its notes from `core.fiscal_notes`.
- A biennium no longer read (after its first 90 days of the next) keeps its notes but gets no Revised packages; `--biennium` reads it on demand.
