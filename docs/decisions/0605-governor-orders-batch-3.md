# 0605 Governor executive orders, batch 3

- Date: 2026-12-06
- Task: K-567

## Context

K-169 widens `core.executive_orders` beyond the President and Washington's governor. Decision
0071 surveyed every jurisdiction on 2026-11-22 and listed fifteen good candidates; decision 0596
added the first four (NE, NJ, MT, SD). This batch adds the next five: Missouri, New York, North
Carolina, Virginia, and Wisconsin. Decision 0369 pre-approves any free source whose terms,
`robots.txt`, and the law allow our use, so these need no further owner approval.

Before building each adapter we re-read the site, its `robots.txt`, and the list page once with
the `Kestrel/dev (+https://kestrel.joinclick.co/bot)` User-Agent, at 1 request per second per
host on 2026-12-05. No site in this batch blocked us or disallowed the read:

| State | Adapter | List URL | Text | robots.txt result |
| --- | --- | --- | --- | --- |
| Missouri | `mo-governor-eo` | `https://governor.mo.gov/actions/executive-orders` (`?page=N`, 4 pages) | HTML page on `sos.mo.gov` (no text read) | allowed; only `/core/`, `/profiles/`, and `/README.txt` disallowed |
| New York | `ny-governor-eo` | `https://www.governor.ny.gov/executiveorders` (`?page=N`, 25 pages) | PDF on the same host (a scan) | allowed; only Drupal internals disallowed |
| North Carolina | `nc-governor-eo` | `https://governor.nc.gov/news/executive-orders` (`?page=N`, 22 pages) | HTML page on the same host (no text read) | allowed; only Drupal internals disallowed |
| Virginia | `va-governor-eo` | `https://www.governor.virginia.gov/executive-actions/` (one page) | PDF on the same host | allowed; `/archive`, `/modules`, `/mediapublishlive`, and `/_*` disallowed, the list and PDFs are outside them |
| Wisconsin | `wi-governor-eo` | `https://evers.wi.gov/Pages/Newsroom/Executive-Orders.aspx` (one page) | PDF on the same host (a scan) | no rules; `/robots.txt` returns the SharePoint "page not found" HTML |

All five sources are free, need no key, and are static server-rendered HTML. Three page their
list with `?page=N`; two have one page. Every order starts `in_effect`, because none of the five
lists has a status column in its own words.

## Decision

- Add one adapter per state, each with a recorded list fixture (a second pager page where the
  list pages), a hand-edited "after" copy for change detection, one official PDF or detail page,
  parser tests, an idempotency test, and a change-detection test. The five adapters are also
  freshness targets at two days, all year, in Alembic revision `k567_gov_orders` (following
  `k561_code_levels`) and in `packages/schema/schema.sql`.
- Missouri: parse the Drupal view. The printed date is the state's own calendar date (the
  `<time>` value is UTC, so it is not used). The title is the description after the order link.
  When another row's description says an order "is rescinded", that order is marked `rescinded`
  with the source's words, so 26-19 is rescinded by 26-20. The order link is the Secretary of
  State's HTML page; the full text is not read and the page links the official copy.
- New York: parse the cards. "No. 65.2" and "No 62" both read, and the title drops the "No. N:"
  prefix. The order's page is the official link and the PDF is the text URL. The PDFs are image
  scans, so `full_text` stays null and the page links the official copy.
- North Carolina: parse the table. The list also carries Council of State concurrence
  documents, which are not orders; the adapter skips and counts them as `not_an_order`, so they
  cannot collide with the order they name. The order's page is the official link; its full text
  is not read.
- Virginia: parse `p.eoselect` and `p.edselect`. The page prints the same block twice, so a row
  is stored once. An `eoselect` row is `executive_order`; a row under `edselect` is
  `executive_directive`, as the task requires. The number keeps its prefix (`EO-23`, `ED-6`), so
  an order and a directive with the same digits cannot collide under the jurisdiction-and-number
  key. The PDF link is both the official link and the text URL.
- Wisconsin: parse the SharePoint table. The table also lists the COVID-19 emergency orders,
  which are not executive orders; they are skipped and counted as `not_an_order`. The list labels
  two different rows #269: the first (July 17, 2025) links the official `EO269` PDF and is kept;
  the older (June 30, 2025) links `EO268` and is skipped and counted as `duplicate_number`. The
  PDFs are scans, so `full_text` stays null and the page links the official copy.
- A paged list is followed to its last page once on each run, with a guard of 100 pages. A page
  the fetcher cannot read stops the list; the fetcher has already logged why, and the orders
  already read stay as they were (orders are never deleted).

## Left out

- Good candidates still to build from decision 0071: **AZ, DE, FL, GA, MI, PR**. Each has a
  static list with a number, title, date, and link. Arizona asks for a 10-second crawl delay.
- Possible sources (number, date, or title buried in prose or a PDF name, or an unclear pager):
  AL, AK, AR, CA, CT, HI, ID, IL, IN, IA, LA, MD, NV, NM, ND, SC, UT, VT, WV. Arkansas and Utah
  also ask for a 10-second crawl delay.
- Blocked to an automated reader (403 or a bot challenge, `robots.txt` included): CO, KS, ME,
  MA, MN, MS, NH, OH, RI, TN, DC. We do not work around a block.
- Disallowed by `robots.txt`: OK (`User-agent: *`, `Disallow: /`).
- No static list (a postback or JavaScript-only list): KY, OR, PA, TX, WY.
- No jurisdiction in this batch was skipped; MO, NY, NC, VA, and WI are built here.

## Consequence

- The five lists load through `python -m kestrel_ingest.orders all` after the next scheduled run
  and appear on `/executive-orders` and the health page without a page change.
- Missouri's 26-19 shows as rescinded, as the Governor's own list says. Virginia's directives
  appear as directives, not as executive orders. North Carolina's concurrence documents and
  Wisconsin's emergency orders are not stored as executive orders.
- New York and Wisconsin orders have no Kestrel text until the source publishes a text-layer
  PDF; the page says so and links the official copy. Missouri and North Carolina orders link
  their official HTML page and likewise carry no Kestrel text.
- Wisconsin has no stored order 268: its list mislabels that row #269 and gives only the
  `EO268` PDF filename as evidence. We do not infer the number from the filename.
