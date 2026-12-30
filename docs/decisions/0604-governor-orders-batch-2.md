# 0604 Governor executive orders, batch 2

- Date: 2026-12-06
- Task: K-566

## Context

K-169 widens `core.executive_orders` beyond the President and Washington's governor. Decision
0071 surveyed every jurisdiction on 2026-11-22 and listed fifteen good candidates. Batch 1
(decision 0596) added Nebraska, New Jersey, Montana, and South Dakota. This batch adds the next
five: Arizona, Delaware, Florida, Georgia, and Michigan. Decision 0369 pre-approves any free
source whose terms, `robots.txt`, and the law allow our use, so these need no further approval.

Each site and its `robots.txt` were re-read on 2026-12-06 with the
`Kestrel/dev (+https://kestrel.joinclick.co/bot)` User-Agent, at one request a second per host,
or slower where the site asks. Arizona asks for a 10 second crawl delay, and the shared fetcher
honours it. No site in this batch blocked us:

| State | Adapter | List URL | Text | `robots.txt` |
| --- | --- | --- | --- | --- |
| Arizona | `az-governor-eo` | `https://azgovernor.gov/executive-orders` (`?page=N`, 5 pages) | The order's detail page, whose body holds the text and which links the official PDF (`/office-arizona-governor/executive-order/2026-03`) | allowed; `Crawl-delay: 10` for `*` |
| Delaware | `de-governor-eo` | `https://governor.delaware.gov/executive-orders/` (`/page/N/`, 2 pages) | PDF (`/wp-content/uploads/.../EO29_...pdf`); the detail page is `/executive-orders/executive-order-29/` | allowed (`*` only disallows `/wp-admin`) |
| Florida | `fl-governor-eo` | `https://www.flgov.com/eog/news/executive-orders?field_date_value=All` (`&page=N`, 86 pages) | PDF (`/eog/sites/default/files/executive-orders/2026/EO 2026-258.pdf`) | allowed; the Cloudflare content signal allows search and reference use, which is ours |
| Georgia | `ga-governor-eo` | `https://gov.georgia.gov/executive-action/executive-orders/2026` (one page per year, 2019-2026) | PDF (`/document/2026-executive-order/12042601/download`) | allowed; only `/core/`, `/profiles/`, admin, and user paths are disallowed |
| Michigan | `mi-governor-eo` | `https://legislature.mi.gov/Laws/ExecutiveOrders` (`?year=YYYY`, 1993-2026) | PDF (`/Home/GetObject?objectName=2026-EO-01`) | no `robots.txt` (the path returns the site's 404 page), so no rules |

## Decision

- Add one adapter per state, each with recorded first and second pages, a hand-edited "after"
  copy for change detection, one text fixture (a detail page or PDF), parser tests, an
  idempotency test, and a change-detection test. Each adapter is also a freshness target at two
  days, all year. There is no table change: `core.executive_orders` already takes any
  jurisdiction, and every order here is an `executive_order`.
- **Arizona:** parse the Drupal nodes. The number is `2026-03`, the title is the h4, the date is
  the `div.date`, and the detail page is the source and text link. The list's separate Download
  link carries a token, so it is not stored; the detail page's body is stable and links the
  official PDF. The pager is followed to page 5 (the guard is 60).
- **Delaware:** parse the WordPress `li[data-year]` items. The detail page is the source link and
  the official PDF is the text link. The pager has two pages; the older archive is on the Public
  Archives site the page links to, not this list.
- **Florida:** parse the Drupal views table. The list defaults to the current year, so the
  adapter asks for every year (`field_date_value=All`) and follows the pager through 86 pages,
  2019 to 2026. The link text is `#2026-258 calls for ...`; the number is `2026-258` and the
  title is the words after it. The date is the row's `time` attribute.
- **Georgia:** parse the views table, one page per year. The number `12.04.26.01` gives the
  signed date, `2026-12-04`, because Georgia prints no date column of its own. The year
  navigation is followed from 2026 to 2019. The archive page only links former Governor Nathan
  Deal's separate site for 2011-2019, so it is not read. The PDFs are scans with no text layer:
  `full_text` stays null and the page links the official copy, as Washington's scan rule does.
- **Michigan:** the list has no date column (decision 0071 noted this), so a new order's PDF is
  read once to learn its signed date from the order's own `Date:` line and to store its text.
  A stored order reuses its date on later runs, so the daily run reads only new PDFs. A PDF with
  no text layer or no date line is skipped as `no_date`, never a failed run. The year menu is
  followed from 2026 to 1993. Many older PDFs are scans, so those rows are skipped; the recent
  years load.
- No state in this batch was skipped. The rest of decision 0071's good candidates remain for
  later batches: Missouri, New York, North Carolina, Virginia, and Wisconsin are batch 3
  (K-567, decision 0605), and Puerto Rico is still to do. The possible group (AL, AK, AR, CA, CT,
  HI, ID, IL, IN, IA, LA, MD, NV, NM, ND, SC, UT, VT, WV) is still follow-up work, and the
  left-out group (blocked, disallowed by `robots.txt`, or no static list) stays out as decision
  0071 and decision 0268 record.

## Consequence

- The five lists load through `python -m kestrel_ingest.orders all` after the next scheduled run,
  and appear on `/executive-orders` and the health page without a page change.
- Arizona's first run reads up to 200 detail pages for text at 10 seconds each, so its text
  finishes over time; the list itself is complete on the first run.
- Michigan's first run reads one PDF per new order to learn its date. That is about 400 requests
  at one a second, so it takes several minutes; later runs read only new orders. Orders whose PDF
  is a scan stay out until the source publishes a text layer, and the health page shows the run
  as successful because a skipped row is not an error.
- Georgia's orders have no Kestrel text until the source publishes a text-layer PDF. The page
  says so and links the official copy.
