# 0609 Governor executive orders, batch 7

- Date: 2026-12-06
- Task: K-571

## Context

K-169 widens `core.executive_orders` beyond the President and Washington's governor. Decision
0071 surveyed every jurisdiction on 2026-11-22: fifteen good candidates and nineteen possible
sources whose number, title, or date has to be dug out of prose, a PDF name, or the full text.
Decision 0596 built the first four good candidates (NE, NJ, MT, SD), and decision 0605 the next
five (MO, NY, NC, VA, WI). This batch takes five of the possible states: North Dakota, South
Carolina, Utah, Vermont, and West Virginia. Decision 0369 pre-approves any free source whose
terms, `robots.txt`, and the law allow our use, so none of these needed further approval.

Before building each adapter we re-read the site, its `robots.txt`, and the list page with the
`Kestrel/dev (+https://kestrel.joinclick.co/bot)` User-Agent, at 1 request per second per host
(10 seconds for Utah, whose `robots.txt` asks for that crawl delay). No site blocked us or
disallowed the read:

| State | Adapter | List URL | Text link | `robots.txt` result | Result |
| --- | --- | --- | --- | --- | --- |
| North Dakota | — | `https://www.governor.nd.gov/executive-orders` (one page, 28 rows, 2024-2026) | PDF on the same host | allowed; only Drupal internals and admin paths disallowed | left out: the list prints no signed date, and the sampled PDFs are scans with no text layer |
| South Carolina | `sc-governor-eo` | `https://governor.sc.gov/executive-branch/executive-orders` (one page, 453 rows, 2017-2026) | official PDF on the same host | allowed; only Drupal internals and admin paths disallowed | built: 393 orders; 60 older rows print no date and count as `no_date` |
| Utah | `ut-governor-eo` | `https://governor.utah.gov/executive-orders/` (one page under a heading per year, 2021-2026) | PDF on the same host | allowed; only `/wp-admin/` is disallowed, and `Crawl-delay: 10` is honored by the shared `Fetcher` | built: 23 orders; 20 rows print no number and 7 repeat a number |
| Vermont | `vt-governor-eo` | `https://governor.vermont.gov/document-types/executive-orders` (`?page=N`, 10 documents a page, 14 pages today) | the order's HTML page on the same host (no text read) | allowed; only Drupal internals and admin paths disallowed | built: 13 orders in the two recorded pages, with 6 repeated `03-23` documents and one news item skipped |
| West Virginia | `wv-governor-eo` | `https://governor.wv.gov/executive-orders` (one page, 10 rows, 2025) | PDF on `apps.sos.wv.gov` (`readpdf.aspx?DocID=`) | allowed; only Drupal internals and admin paths disallowed | built: 10 orders |

All five sources are free, need no key, and are static server-rendered HTML. North Dakota's
`robots.txt` allows the list; the missing field, not access, is why it is left out.

## Decision

- Add one adapter per built state, each with recorded list fixtures (a second pager page for
  Vermont), a hand-edited "after" copy for change detection, one official PDF or detail page,
  parser tests, an idempotency test, and a change-detection test. The four adapters are freshness
  targets at two days, all year, in Alembic revision `k571_gov_orders` and in
  `packages/schema/schema.sql`. The revision follows `k567_gov_orders`: the task named
  `k561_code_levels`, but K-567 merged first and is the head this branch builds on.
- **South Carolina.** Walk the order anchors rather than paragraphs, because part of the page
  puts several rows in one paragraph separated by `<br>`. The link text is the number ("2026-30"),
  the signed date is the `YYYY-MM-DD` prefix in the official PDF's path, and the title is the
  note after the official and Text Alternative links. Sixty rows from 2017-2021 print no date in
  the path; batch 1's rule counts them as `no_date` rather than inventing one. The official PDFs
  are scans, so `full_text` stays null and the page links the official copy.
- **Utah.** Walk the list items under each year heading. A date without a year ("July 22:") takes
  its section's year, and a one-digit sequence ("2025-6") is stored zero-padded ("2025-06") so
  the key is stable. Twenty rows print no number, including all fifteen of 2021, and count as
  `no_number`. The office mislabels its 2022 orders "2023-01" through "2023-07", which collide
  with the real 2023 orders; the first row for a number is kept and the repeat counts as
  `duplicate_number`, as Wisconsin's repeated number does in decision 0605. The PDF is both the
  official link and the text; the 2026-01 fixture carries its text. The shared `Fetcher` reads
  Utah's `Crawl-delay: 10` from `robots.txt` and honors it, so the adapter adds no separate
  delay.
- **Vermont.** Parse the Drupal cards. The heading holds the number ("EXECUTIVE ORDER NO. 06-26")
  and `div.field--name-field-date` the signed date. Some cards print a title after the date; on
  the others the title lives only in the page slug ("eo-06-26-local-media-considerations-..."),
  so the parser reads the slug, and when the slug has no words beyond the number it keeps the
  heading. The order's HTML page is the official link; this batch does not add an HTML text
  reader, so `text_url` is null and the page links the official copy, as Missouri and North
  Carolina do in decision 0605. The page lists several documents under the same number (the 2023
  addenda are all "03-23"); the first is kept and the rest count as `duplicate_number` instead of
  rewriting the same row on every run.
- **West Virginia.** Parse the paragraphs: "Executive Order 1-25: Title (1/14/2025)". The number,
  title, and date (m/d/yyyy) are all on the list. The PDF on the Secretary of State's site is
  both the official link and the text; it is a scan, so `full_text` stays null and the page links
  the official copy.
- **North Dakota is left out.** Its one-page list gives the number, title, and PDF link for its
  28 rows, but no signed date for any of them. `core.executive_orders.signed_on` is not null, and
  batch 1's rule is to count a row with no usable date as `no_date` rather than invent one. Three
  of the four sampled PDFs are scans with no text layer (2026-07.2, 2025-09, 2024-01); one
  (2026-01) has a text layer, but the list gives no date to use for the others and this task does
  not add OCR. A whole-list adapter would therefore store nothing, so following decision 0607's
  Idaho, Illinois, and Indiana precedent we do not add one. Revisit if the list prints a date or
  a later task reads a date from every detail file.
- No new dependency, no key, no production access.

### Left out

- Good candidates still to build from decision 0071: **AZ, DE, FL, GA, MI, PR**. Arizona asks
  for a 10-second crawl delay.
- Possible sources still to build: AL, AK, AR, CA, CT, HI, ID, IL, IN, IA, LA, MD, NV, NM, and
  ND. ND's reason is above; the rest are for later batches.
- Blocked to an automated reader (403 or a bot challenge, `robots.txt` included): CO, KS, ME,
  MA, MN, MS, NH, OH, RI, TN, DC. We do not work around a block.
- Disallowed by `robots.txt`: OK (`User-agent: *`, `Disallow: /`).
- No static list (a postback or JavaScript-only list): KY, OR, PA, TX, WY.

## Consequence

- The four lists load through `python -m kestrel_ingest.orders all` after the next scheduled run
  and appear on `/executive-orders` and the health page without a page change.
- South Carolina's 60 undated older orders and Utah's 20 unnumbered rows are counted in the run
  log, not silently dropped. Utah's 2022 orders are labelled 2023 by the source and collide
  with the real 2023 orders; the seven repeats are counted, not stored twice.
- Vermont has one stored order for the 2023 "03-23" documents, the first the list shows; the
  addenda are visible in the source but not as separate Kestrel orders.
- South Carolina and West Virginia orders have no Kestrel text until the source publishes a
  text-layer PDF; the page says so and links the official copy. Utah's text comes from its PDF.
- North Dakota remains covered by no order adapter; its orders do not appear on
  `/executive-orders` until a later task can supply a date.
