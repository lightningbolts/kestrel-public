# 0607 Governor executive orders, batch 5

- Date: 2026-12-05
- Task: K-569

## Context

K-169 widens `core.executive_orders` beyond the President and Washington's governor. Decision 0071
surveyed every jurisdiction on 2026-11-22 and listed nineteen possible states beyond the fifteen
good candidates. Decision 0596 built the first four good candidates: Nebraska, New Jersey,
Montana, and South Dakota. This batch takes five of the possible states: Connecticut, Hawaii,
Idaho, Illinois, and Indiana.

Decision 0369 pre-approves any free source whose terms, `robots.txt`, and the law allow our use,
so none of these needs further owner approval. Before building each adapter we re-read the site,
its `robots.txt`, and the list pages once with the `Kestrel/dev (+https://kestrel.joinclick.co/bot)`
User-Agent, at 1 request per second per host. No site blocked us or disallowed the read.

| State | Adapter | List URL | Text link | `robots.txt` result | Result |
| --- | --- | --- | --- | --- | --- |
| Connecticut | `ct-governor-eo` | `https://portal.ct.gov/governor/governors-actions/executive-orders?Page=N`, 10 articles a page, 23 pages | the PDF on the article's title link, under `/-/media/office-of-the-governor/executive-orders/` | allowed: `User-agent: *` / `Allow: /`, with `/sitecore/*`, search results, and beta paths disallowed | built: 230 orders, 1971-2026 |
| Hawaii | `hi-governor-eo` | `https://governor.hawaii.gov/category/newsroom/executive-orders/` and `/page/N/`, 10 posts a page, 3 pages | the PDF on each post's `h3` link, under `/wp-content/uploads/` | allowed: `User-agent: *` / `Allow: /` | built: 22 orders |
| Idaho | — | `https://gov.idaho.gov/executive-orders/`, one Elementor accordion per year, 94 PDFs | the PDF on each link | allowed: `User-agent: *` / `Disallow: /wp-admin/` | left out: the list has no date, and the sampled PDF's text has no date either |
| Illinois | — | `https://www.illinois.gov/government/executive-orders.html`, one 1 MB AEM page, 2,230 PDF links including translations | the English PDF on each item | allowed: `User-agent: *` / `Allow: /` | left out: the item title is only the order number, there is no date, and the PDFs are scans with no text layer |
| Indiana | — | `https://www.in.gov/gov/newsroom/executive-orders/`, one page, 204 PDF links | the PDF on each list item | allowed: `User-agent: *` with no `Disallow` rule | left out: the list has no date, and the PDFs are scans with no text layer |

## Decision

- **Connecticut.** Parse the Sitecore articles in `article.new-cg-c-press-rel__item`. The list
  pages with `?Page=N`, ten articles a page; the first page says "Page 1 of 23, 230 total results".
  The title link is the order's PDF and the description is the order's title. When the
  description is empty (22 older Rell orders), the link text is the title.
  - Each governor restarted the numbering: "Executive Order No. 14" appears under Lamont in 2021
    and under Rell in 2006. The key is jurisdiction and number, so an order whose title names a
    governor stores the surname before the number (`Rell-14`, `Malloy-68`, `Rowland-27`). Modern
    orders keep the source's own number (`26-3`, `14F`, `7KK`). No other state in this batch
    needed this.
  - The list prints `M/D/YYYY`; the PDF's "Dated at Hartford" date matches the list.
  - Connecticut prints no status column, so every order starts `in_effect`.
- **Hawaii.** Parse the WordPress category's ten posts a page over three pages. The title carries
  the number ("Executive Order 26-02", "EO 25-05", "Land Executive Order 4695"); one early order
  ("EXECUTIVE ORDER TO PROMOTE AND EXPEDITE RENEWABLE ENERGY...") has its number only in the PDF
  file name, so the parser reads `...Executive-Order-No.-25-01.pdf`. A news release about an
  order has no number and is counted as `no_number`. The eight "Land Executive Order" posts are
  executive orders about land and are stored as such, with their four-digit numbers.
  - The list prints only a posted date ("Posted on Jun 12, 2026"), not a signing date. Kestrel
    stores that date as the order's date: it is the source's own calendar date and the only one
    the source gives (rule 7, decision 0071's HI row). The order page will show it as the date.
  - PDF links carry a `#new_tab` fragment; the parser strips it, so the stored URL is the file.
  - Hawaii prints no status column, so every order starts `in_effect`.
- **Idaho, Illinois, and Indiana are left out.** Each has a static, allowed list, so access is not
  the problem; the missing field is the date. `core.executive_orders.signed_on` is not null, and
  batch 1's rule is to count a row with no usable date as `no_date` rather than invent one. A
  whole list with no date would therefore store nothing. Idaho's sampled PDF text also has no
  date, and the sampled Illinois and Indiana PDFs are scans with no text layer, so the date
  cannot be read from the order either without OCR, which this task does not add. Revisit if the
  sites add a date to the list or if a later task reads a date from each detail page.
- **Freshness and health.** Both adapters get a freshness target at two days, all year, in
  Alembic revision `k569_gov_orders` (following `k561_code_levels`) and in
  `packages/schema/schema.sql`. They are added to the health test's expected targets and to the
  web app's plain source names. No new dependency, no key, no production access.
- **Tests.** Each built state has recorded list fixtures (Connecticut all 23 pages, Hawaii all
  three), one PDF, a hand-edited "after" copy of page 1 for change detection, a parser test,
  idempotency, and change detection. Tests never call a source (rule 14).

## Consequence

- The two lists load through `python -m kestrel_ingest.orders all` after the next scheduled run
  and appear on `/executive-orders` and the health page without a page change.
- Connecticut's pre-2019 orders show a governor-prefixed number (`Rell-14`) because every
  administration restarted its own numbering. The number is the source's number plus the
  governor's name the source prints in the same title, not a new sequence.
- Hawaii's dates are posted dates, not necessarily the day the governor signed; the source prints
  no other date. The order page still links the official PDF.
- Idaho, Illinois, and Indiana remain covered by no order adapter. The rest of decision 0071's
  possible list (Alabama, Alaska, Arkansas, California, Iowa, Louisiana, Maryland, Nevada, New
  Mexico, North Dakota, South Carolina, Utah, Vermont, and West Virginia) is still to do, as are
  the good candidates AZ, DE, FL, GA, MI, MO, NY, NC, VA, WI, and PR (decision 0596's list
  stands).
