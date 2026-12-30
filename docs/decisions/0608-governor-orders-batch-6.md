# 0608 Governor executive orders, batch 6

- Date: 2026-12-06
- Task: K-570

## Context

K-169 widens `core.executive_orders` beyond the President and Washington's governor. Decision
0071 surveyed every jurisdiction on 2026-11-22 and listed fifteen good candidates and nineteen
possible ones. Batch 1 (decision 0596) added Nebraska, New Jersey, Montana, and South Dakota.
This batch adds five from the possible group: Iowa, Louisiana, Maryland, Nevada, and New Mexico.
Decision 0369 pre-approves any free source whose terms, `robots.txt`, and the law allow our use,
so these need no further approval.

Each site and its `robots.txt` were re-read on 2026-12-06 with the
`Kestrel/dev (+https://kestrel.joinclick.co/bot)` User-Agent, at one request a second per host.
No site in this batch blocked us or disallowed the list or its documents:

| State | Adapter | List URL | Text link | `robots.txt` |
| --- | --- | --- | --- | --- |
| Iowa | `ia-governor-eo` | `https://governor.iowa.gov/meet-governor-kim-reynolds/executive-orders` (one page) | The order's PDF on `legis.iowa.gov` or `governor.iowa.gov`, or the press release that links it | allowed; only Drupal internals, `/admin/`, and `/search/` disallowed |
| Louisiana | `la-governor-eo` | `https://doa.la.gov/doa/osr/executive-orders/` (current year, one page) | The order's DOCX or PDF under `/media/` | no `robots.txt` (the path answers 404), so no rules |
| Maryland | `md-governor-eo` | `https://governor.maryland.gov/official-actions/executive-orders` (`?instance_overrides_key=…&page=N`, three pages) | The order's PDF at `/media/<id>` | allowed; only Drupal internals, `/admin/`, and `/search/` disallowed |
| Nevada | `nv-governor-eo` | `https://www.gov.nv.gov/executive-actions/executive-orders/2026-executive-orders/` (one page per year, 2023-2026) | The order's detail page, whose body holds the text | `User-agent: *` / `Allow: /` |
| New Mexico | `nm-governor-eo` | `https://www.governor.state.nm.us/about-the-governor/executive-orders/` (2025-2026) and its `…/executive-orders-archive/` page (2019-2024) | The order's PDF on `governor.state.nm.us` | `User-Agent: *` / `Allow: /`, with a sitemap |

## Decision

- Add one adapter per state, each with recorded list page(s), a hand-edited "after" copy for
  change detection, one text fixture, parser tests, an idempotency test, and a change-detection
  test. Each adapter is also a freshness target at two days, all year. There is no table change:
  `core.executive_orders` already takes any jurisdiction, and every order here is an
  `executive_order`.
- **Iowa:** parse the one-page `ul` of prose entries. The number is in the link text
  ("Executive Order No. 12"), the title is the summary after the dash, and the date is the last
  date in the summary ("... on January 5, 2026"). Twenty entries are listed; the three newest
  (18, 19, 20) print no date and are skipped as `no_date`, so 17 load. The text is the order's
  PDF where there is one (one entry links a press release, whose text is read as HTML).
- **Louisiana:** parse the current year's `JML 26-NNN - Title` links. The list prints no date, so
  a new order's DOCX or PDF is read once to take the date from its own signature block ("... on
  this 7th day of January, 2026") and to store its text; a stored order reuses its date. The
  number is stored as `26-001`. The Archives tab is a separate page that also lists the Louisiana
  Register, not this list, so it is not read in this change.
- **Maryland:** parse the `li.maryland-listing-item` cards. The number is inside the title
  (`EO 01.01.2026.22` or `(EO# 01.01.2026.22)`), the date is the card's date, and the link is the
  PDF. The pager is followed by its `rel="next"` link, with the opaque `instance_overrides_key`
  the page itself gives, through three pages. Three cards print no number and are skipped as
  `no_number`. Five numbers appear twice (amendment and clean copies); the first card is kept and
  the later copy is counted as `duplicate`, so a run with no change writes nothing (rule 4).
- **Nevada:** parse `h2` number plus link title, one page per year, following the year navigation
  from 2026 back to 2023 (26 orders). The list has no date, so a new order's detail page is read
  once for the date ("... this 17th day of September, in the year two thousand twenty-six") and
  the text; a stored order reuses its date.
- **New Mexico:** parse the server-rendered `p.eo-entry` entries and the following title
  paragraph. The main page lists 2025-2026 (577 orders) and links the archive page for 2019-2024
  (720 orders), which the loader follows. The list has no date, so a new order's PDF is read once
  for the date ("DONE AT THE EXECUTIVE OFFICE THIS 29TH DAY OF JUNE 2026") and its text. Many
  PDFs are scans with no text layer, so those rows are skipped as `no_date`; the newer text-layer
  PDFs load.
- No state in this batch was left out. The rest of decision 0071's good candidates remain for
  later batches (Arizona, Delaware, Florida, Georgia, Michigan; Missouri, New York, North
  Carolina, Virginia, Wisconsin; Puerto Rico are batches 2, 3, and 4 or still to do), and the
  remaining possible states are follow-up work. The left-out group (blocked, disallowed by
  `robots.txt`, or no static list) stays out as decision 0071 and decision 0268 record.

## Consequence

- The five lists load through `python -m kestrel_ingest.orders all` after the next scheduled
  run, and appear on `/executive-orders` and the health page without a page change.
- Louisiana, Nevada, and New Mexico read one document per new order to learn its date. That is
  about 116 requests for Louisiana and a few dozen for Nevada; New Mexico's first run reads up to
  about 1,300 PDFs at one a second, so it takes about 20 minutes once. Later runs read only new
  orders.
- New Mexico's scanned PDFs have no Kestrel text and no date, so those orders stay out until the
  source publishes a text-layer copy. The run still succeeds, because a skipped row is not an
  error; the health page shows the run as successful.
- Maryland's repeated numbers keep the first card. A later clean copy of an order is not stored
  as a second order, and a run with no change writes nothing.
