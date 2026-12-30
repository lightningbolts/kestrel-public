# 0596 Governor executive orders, batch 1

- Date: 2026-12-05
- Task: K-169

## Context

K-169 widens `core.executive_orders` beyond the President and Washington's governor. Decision
0071 surveyed every jurisdiction on 2026-11-22 and listed fifteen good candidates. This batch
adds the first four: Nebraska, New Jersey, Montana, and South Dakota. Decision 0369 pre-approves
any free source whose terms, `robots.txt`, and the law allow our use, so these need no further
owner approval.

Before building each adapter we re-read the site, its `robots.txt`, and the list page once with
the `Kestrel/dev (+https://kestrel.joinclick.co/bot)` User-Agent, at 1 request per second per
host. No site in this batch blocked us or disallowed the read:

| State | Adapter | List URL | Text |
| --- | --- | --- | --- |
| Nebraska | `ne-governor-eo` | `http://govdocs.nebraska.gov/docs/pilot/pubs/eoindex.html` | PDF at `eofiles/<number>.pdf` |
| New Jersey | `nj-governor-eo` | `https://www.nj.gov/infobank/eo/057sherrill/approved/eo_archive.shtml` | PDF at `/infobank/eo/057sherrill/pdf/EO-<number>.pdf` |
| Montana | `mt-governor-eo` | `https://gov.mt.gov/Documents/GovernorsOffice/executiveorders/` | PDF at `View?doc=<file>` |
| South Dakota | `sd-governor-eo` | `https://sdsos.gov/general-information/executive-actions/executive-orders/search/` | PDF under `assets/<year> Executive Orders/` |

Nebraska's `robots.txt` allows `/docs/pilot/`; New Jersey's allows the Infobank; Montana serves
an HTML 404 for `/robots.txt` (no rules); South Dakota lists only named crawlers, not Kestrel's.
All four lists are one page. Their orders have no status column, so every order starts
`in_effect` and only the source's own words can change it later.

## Decision

- Add `core.executive_orders.order_type`, text and not null with a `CHECK` of `executive_order`,
  `proclamation`, `memorandum`, `executive_directive`, and `administrative_order`. Its default is
  `executive_order`, so every existing row stays an executive order. The snapshot, content hash,
  and normalizer carry the field. Alembic revision `k169_order_type`, following `k496_az_jlbc`.
- Add one adapter per state, each with a recorded list fixture, a hand-edited "after" copy for
  change detection, one PDF fixture, parser tests, an idempotency test, and a change-detection
  test. The four adapters are also freshness targets at two days, all year.
- Nebraska: parse the three-column table. Skip six numbered rows with no usable date and four
  older prose declarations with no number, counting them as `no_date` and `no_number` rather than
  errors, so the run succeeds.
- New Jersey: parse Governor Sherrill's table. The page is one governor's archive; a later
  governor gets a new list URL, as decision 0071 anticipated.
- Montana: parse the Bootstrap cards. A card misspells "Order" as "Ordcr"; the number regex still
  reads it. The number is stored as `11-2026` and `6-2024`, without the words around it.
- South Dakota: parse the table per year. The title is the first link in the cell, not the sets of
  rescinded orders linked beside it. Its PDFs are scans with no text layer, so `full_text` stays
  null and the page links the official copy, as Washington's scan rule does.
- No state in this batch was skipped. The other good candidates in decision 0071 (AZ, DE, FL,
  GA, MI, MO, NY, NC, VA, WI, PR) remain for later batches. Sites that block automated readers
  or disallow them in `robots.txt` stay left out, as decision 0071 and decision 0268 record.

## Consequence

- The four lists load through `python -m kestrel_ingest.orders all` after the next scheduled
  run, and appear on `/executive-orders` and the health page without a page change.
- Every existing order keeps `executive_order`. The content hash leaves the type out when it is
  `executive_order` and includes it otherwise, so stored hashes stay valid and no `changed_at`
  moves on the first run after deploy (rule 4).
- South Dakota orders have no Kestrel text until the source publishes a text-layer PDF. The page
  says so and links the official copy.
