# 0606 Governor executive orders, batch 4

- Date: 2026-12-05
- Task: K-568

## Context

K-169 widens `core.executive_orders` beyond the President and Washington's governor. Decision
0071 surveyed every jurisdiction on 2026-11-22 and listed fifteen good candidates. Batch 1 added
Nebraska, New Jersey, Montana, and South Dakota (decision 0596). This batch adds Puerto Rico,
Alabama, Alaska, Arkansas, and California. Decision 0369 pre-approves any free source whose
terms, `robots.txt`, and the law allow our use, so none of these needed further approval.

Before building each adapter we re-read the site, its `robots.txt`, and the list page with the
`Kestrel/dev (+https://kestrel.joinclick.co/bot)` User-Agent, at 1 request per second per host
(10 seconds for Arkansas between page reads). No site in this batch blocked us or disallowed the
read:

| State | Adapter | List URL | Text link | robots.txt |
| --- | --- | --- | --- | --- |
| Puerto Rico | `pr-governor-eo` | `https://www.estado.pr.gov/ordenes-ejecutivas` (Webflow pager `?75a730f5_page=N`, 50 a page) | PDF on `docs.pr.gov` | allowed; only a Sitemap line |
| Alabama | `al-governor-eo` | `https://governor.alabama.gov/newsroom/category/executive-orders/` (WordPress `/page/N/`, 10 a page) | HTML article the list links | allowed (`User-agent: *`, `Disallow:` empty) |
| Alaska | `ak-governor-eo` | `https://gov.alaska.gov/administrative-orders/` (Divi `/page/N/?et_blog`, 50 a page) | HTML article the list links | allowed (`User-agent: *`, `Disallow:` empty) |
| Arkansas | `ar-governor-eo` | `https://governor.arkansas.gov/newsroom/?_post_type=executive_orders` (WordPress `/page/N/`, 10 a page) | HTML article the list links | allowed; `Crawl-delay: 10` is written for bingbot, and the adapter waits 10 seconds between pages anyway |
| California | `ca-governor-eo` | `https://www.gov.ca.gov/wp-json/wp/v2/posts?categories=27&per_page=100` (WordPress REST, 100 a page) | PDF linked in the post body | allowed; only `/wp-admin/` is disallowed |

All five lists load through the normalizer and need no schema change: `core.executive_orders`
already takes any jurisdiction and the `order_type` column landed with batch 1.

## Decision

- Add one adapter per state, each with its first list page, second pager page, one document
  fixture, parser tests, an idempotency test, and a change-detection test. The five adapters are
  freshness targets at two days, all year (Alembic `k568_gov_orders`).
- Puerto Rico parses the Webflow cards. Its status column is the only one in this batch:
  Activa and Enmendada are `in_effect`, Derogada is `rescinded`, and the Spanish word stays in
  `source_status`. Two `OE-… ENG` cards on the second page are English copies of orders already
  listed, not separate orders; they count as `no_number`.
- Alabama parses the newsroom articles. The h2 is the number and the first excerpt paragraph is
  the short title; an empty excerpt falls back to the h2. "Amendment No. 1 to Executive Order
  709" is not a new order under number 709, so it counts as `no_number`.
- Alaska calls its documents Administrative Orders, so every row has `order_type` set to
  `administrative_order`. The list has no separate title, so the first paragraph of the post is
  the title. Two posts carry Administrative Order 345; the table keys by number, so the first
  (newest) is stored and the repeat is counted as `duplicate` instead of being rewritten every
  run.
- Arkansas has the number only in the first line of the post prose ("EO 26-16"). The press
  headline is the title, and posts without an EO number (proclamations, flag notices) count as
  `no_number`. The adapter waits 10 seconds between page reads, as the site asks crawlers not to
  hurry.
- California's RSS feed and archive list do not print the order number; it is in the post body
  (N-9-26), and the linked PDF name often carries it too. The adapter therefore reads the same
  site's WP REST JSON for category 27, 100 posts a request, instead of fetching 183 post pages
  every day. A numbered post in the Proclamations category is a `proclamation`; the rest are
  `executive_order`. Posts with no number count as `no_number`. The first PDF in the body is the
  text link, so California stores the signed order's text.
- Alabama, Alaska, and Arkansas list an HTML article rather than a PDF, and this batch does not
  add an HTML text reader. Their `text_url` is null, `full_text` stays null, and the order page
  links the official article, as Washington's scan rule does.
- No state in this batch was left out. The rest of decision 0071's good candidates (AZ, DE, FL,
  GA, MI, MO, NY, NC, VA, WI) remain for later batches. Sites that block automated readers or
  disallow them in `robots.txt` stay left out, as decision 0071 and decision 0268 record.

## Consequence

- The five lists load through `python -m kestrel_ingest.orders all` after the next scheduled run
  and appear on `/executive-orders` and the health page without a page change.
- Puerto Rico's status words are visible in `source_status`; a change from Activa to Derogada
  moves that order's `changed_at` on the next read.
- Alaska has 99 stored orders from the first two list pages rather than 100 rows, because AO 345
  is one order. The duplicate is counted in the run log, not silently dropped.
- California's first run reads two REST pages and then the PDFs of up to 200 numbered orders;
  later daily runs read the same two pages and only the text that is new or whose URL changed.
- Alabama, Alaska, and Arkansas orders have no Kestrel text until a later task adds an HTML text
  reader. Their pages say so and link the official copy.
