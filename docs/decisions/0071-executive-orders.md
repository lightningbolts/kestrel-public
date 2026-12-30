# 0071 Executive orders from the President and governors

- Date: 2026-11-22
- Task: K-60

## Context

Lobbyists follow executive orders as closely as bills: an order can start a rulemaking, set an emergency, or end a program. Kestrel had none. Rule 1 allows only free sources with no key at run time, and rules 3, 4, 12, 13 and 14 apply to every adapter.

The President's orders are in the Federal Register. Each governor publishes orders on a state website, and the sites differ in format, in what they list, and in whether they let a crawler in. We checked every state, D.C. and Puerto Rico on 2026-11-22 (table below).

## Decision

### Sources in this change

| Jurisdiction | Adapter | URL | Format | robots.txt | Key |
| --- | --- | --- | --- | --- | --- |
| United States | `federal-register-eo` | `https://www.federalregister.gov/api/v1/documents.json?conditions[type][]=PRESDOCU&conditions[presidential_document_type][]=executive_order` (1,000 per page, newest first), text from each order's `raw_text_url` | JSON, then plain text wrapped in HTML | `/api/` and `/documents/full_text` allowed | none |
| Washington | `wa-governor-eo` | `https://governor.wa.gov/office-governor/office/official-actions/executive-orders?governor=All&field_executive_order_status_target_id=All&page=N` (25 per page, about 22 pages), text from each order's PDF | HTML table (Drupal views), then PDF | only admin, search and user paths disallowed | none |

- **One table, `core.executive_orders`** (Alembic `0014`). Columns: jurisdiction, number, title, signed date (a `date`, as the source prints it in its own zone, rule 7), issued by, status, the source's own status words, notes, published date and citation (federal only), source URL, text URL, full text, `content_hash`, `first_seen_at`, `changed_at`, the raw object and the last run. The key is jurisdiction and number. Only `kestrel_ingest.orders.store` writes it (rule 2), and the web role may only read it.
- **Status is a closed set:** `in_effect`, `rescinded`, `superseded`, `expired` (text with a CHECK, rule 27). The source's own words stay in `source_status`.
  - Federal: an order's own `executive_order_notes` carry "Revoked by:" or "Superseded by:" lines, which give `rescinded` and `superseded`. Otherwise the order is `in_effect`. No later order needs to be read to know an older one is revoked.
  - Washington: the first word of the table's status cell. Active is `in_effect`; Expired, Superseded and Rescinded map to themselves. Terminated (orders before 1950, not offered by the site's own status filter) counts as `expired`: the order ended, and the table does not say a later order ended it. An unknown word is a parse error for that row, not a guess.
- **Change detection (rule 4).** `content_hash` is SHA-256 of every content field, text included, as canonical JSON. A listed order whose hash matches writes nothing. A new text URL clears the stored text and makes it due again. A run that finds no change writes only its `ingest.runs` row.
- **Raw payloads first (rule 3).** Every list page and every text file goes through the shared `Loader`: payload to R2 and an `ingest.raw_objects` row before it is parsed. `--offline` re-parses stored payloads.
- **Polite reads (rules 12, 13).** The shared `Fetcher`: the Kestrel User-Agent, robots.txt checked, 1 request per second per host. A run reads the whole list (2 federal pages, about 22 Washington pages), then the text of up to 200 orders whose text is due, newest first.
- **Text.** Federal text is the plain text between "Executive Order N of" and "[FR Doc.", with page markers and the signature graphic removed and lines joined into paragraphs. Washington text comes from the PDF with pypdf (already a dependency), lines joined into paragraphs. A PDF with less than 200 characters of text is a scan; its text is stored as none, it is not read again until its URL changes, and the page says the text could not be read and links the official copy.
- **No events.** An event belongs to a bill (`core.bill_events.bill_id`), so orders write none and send no alerts. Alerts on orders are a later task.
- **Orders are never deleted.** The Washington table can shift while it is paged, so an order missing from one read stays as it was.
- **Schedule.** The worker cron runs `python -m kestrel_ingest.orders all` daily at 11:37 UTC under its own lock. The worker-job workflow gets `orders-start` (a detached `all --text-limit 5000`, which reads every order's text once, under 30 minutes per host at 1 request per second) and `orders-status`. Two freshness targets (2 days, all year) put both adapters on the health page.
- **Web.** `/executive-orders` lists orders with filters for jurisdiction, status and the date signed, and sorts by newest, oldest or title, 50 to a page. `/executive-orders/[state]/[number]` shows one order's facts, notes, full text and a link to the official copy. Both are public (`route.public()`), read from the shared cache, and show the as-of time and source. A covered jurisdiction with no orders says so and names the ones we do read. Each legislature's dashboard links to its orders.

### Other states: surveyed, not built here

All 51 other jurisdictions were checked with curl at 1 request per second per host and at most 5 requests per host, with nothing bypassed. **None needs a key.** Verdicts:

- **Good candidates (15):** AZ, DE, FL, GA, MI, MO, MT, NE, NJ, NY, NC, SD, VA, WI, PR. Each has a stable static list with a number, title, a date (except MI) and a link to the text. Puerto Rico is the only source besides Washington with a status field.
- **Possible (19):** AL, AK, AR, CA, CT, HI, ID, IL, IN, IA, LA, MD, NV, NM, ND, SC, UT, VT, WV. A list exists, but the number, date or title has to be dug out of prose, a PDF name or the full text, or the pager is unclear.
- **Left out (17):**
  - Blocked to an automated reader (11): CO, KS, ME, MA, MN, MS, NH, OH, RI, TN, DC. They answer with a 403, a Cloudflare or Radware challenge, or (Ohio) an error page on every path, robots.txt included. We do not work around a block.
  - Disallowed by robots.txt (1): OK (`User-agent: *`, `Disallow: /`).
  - No static list (5): KY (a postback search form), OR, PA, TX and WY (lists built by script).

Each good candidate is one adapter like Washington's: a recorded fixture, a parser test, and a status mapping (most have no status column, so their orders start as `in_effect` and only a notes line can change that). They are follow-up work, one state per change, so each mapping gets its own review. Arizona and Utah ask for a 10-second crawl delay, which the adapter must honor.

Full survey (2026-11-22). Fields: N number, T title, D signed date, S status, L link to text.

| State | List URL | Format | Pager / coverage | robots.txt | Key | Fields per row | Verdict |
|---|---|---|---|---|---|---|---|
| AL | https://governor.alabama.gov/newsroom/category/executive-orders/ | html-list (WordPress `article.category-executive-orders`) | `/page/N/`; Ivey orders up to EO 744 (2017-2026) | allowed | no | N (h2.story-title "Executive Order 744"), T (p.excerpt), D (`time[datetime]`), S no (only in excerpt, e.g. "Rescinding EO 695"), L = HTML detail page | possible (a WordPress `/feed/` probably exists; not checked) |
| AK | https://gov.alaska.gov/administrative-orders/ | html-list (Divi `article.et_pb_post.admin-orders`) | `/page/N/`; Administrative Orders up to No. 362, Dunleavy 2018-2026 | allowed | no | N (h3.entry-title), T only in excerpt, D (span.published), S no, L = HTML detail | possible (Alaska calls them Administrative Orders) |
| AZ | https://azgovernor.gov/executive-orders | html-list (Drupal 7 `div.node-executive-order`) | `?page=N`; Hobbs 2023-2026 | allowed, Crawl-delay 10 | no | N (h3.category "Executive Order: 2026-03"), T (h4 a), D (div.date), S no, L = HTML detail | good candidate (respect the 10 s crawl delay) |
| AR | https://governor.arkansas.gov/newsroom/?_post_type=executive_orders | html-list (Elementor/DCE grid `article.executive_orders`) | `/page/N/`; Sanders 2023-2026 | allowed, Crawl-delay 10 | no | N only inside excerpt text ("EO 26-15"), T is a press headline, D not on the list, S no, L = HTML post | possible (messy) |
| CA | https://www.gov.ca.gov/category/executive-orders/feed/ | rss (WordPress) | 10 newest items; HTML archive `/category/executive-orders/page/N/`; 2019-2026 | allowed | no | N not in the item (N-xx-26 is in the body), T = press headline, D (pubDate), S no, L = post HTML (PDF linked inside) | possible (feed also carries proclamations) |
| CO | https://governorsoffice.colorado.gov/governor/executive-orders | — | — | blocked (governor.colorado.gov timed out; governorsoffice.colorado.gov returns a CloudFront 403, including robots.txt) | no | — | leave out: blocked |
| CT | https://portal.ct.gov/governor/governors-actions/executive-orders | html-list (Sitecore `article.new-cg-c-press-rel__item`) | only about 11 rows in the HTML; how to page is unclear (JS); Lamont 2019-2026 | allowed | no | N (a.cg-c-button-link "Executive Order No. 25-1"), T (div.new-cg-c-press-rel__desc), D (div.new-cg-c-press-rel__date), S no, L = PDF | possible |
| DE | https://governor.delaware.gov/executive-orders/ | html-list (WordPress `li[data-year]`) | `/page/N/`; Meyer 2025-2026, archive back to 1981 | allowed | no | N (a.text-primary "Executive Order #25"), T (div.my-1), D (span), S no, L = PDF and HTML | good candidate |
| FL | https://www.flgov.com/eog/news/executive-orders | html-table (Drupal views `table.table`) | `?page=N` (about 10 pages); 2019/2020-2026 | allowed | no | N+T (a.document "#2026-235 re: ..."), D (`time[datetime]`), S no, L = PDF | good candidate |
| GA | https://gov.georgia.gov/executive-action/executive-orders/2026 (one page per year, 2019-2026, plus an archive page) | html-table (Drupal views) | no pager; about 450 rows in 2026, mostly appointments | allowed | no | N date-coded ("11.17.26.03" = MM.DD.YY.seq), T (td.views-field-field-document-description), D from the number, S no, L = PDF | good candidate |
| HI | https://governor.hawaii.gov/category/newsroom/executive-orders/ | html-list (WordPress `div.post`) | `/page/N/`; Green 2022-2026 | allowed | no | N (h3 "EO 25-06"), T no, D = posted date only, S no, L = PDF | possible |
| ID | https://gov.idaho.gov/executive-orders/ | html-list (Elementor accordion per year) | one page (about 94 PDFs); Little 2019-2026 | allowed | no | N+T (`<a pdf>Executive Order 2026-03</a>: title`), D no, S partly in free text ("repealing and replacing ..."), L = PDF | possible |
| IL | https://www.illinois.gov/government/executive-orders.html | html-list (AEM; one 1 MB page) | one page; about 2,200 PDF links including translations; decades back | allowed | no | N (aria-label), T, D unclear, S no, L = PDF per language | possible (large and messy) |
| IN | https://www.in.gov/gov/newsroom/executive-orders/ | html-list (`ul > li` "Executive Order 26-33`<br>`<a pdf>TITLE</a>") | one page; Braun 2025-2026 | allowed | no | N, T, D no, S no, L = PDF | possible |
| IA | https://governor.iowa.gov/meet-governor-kim-reynolds/executive-orders | html-list (`li`: `<a pdf>Executive Order No. N</a>` – summary) | one page; Reynolds 2017-2026 | allowed | no | N, T = prose summary, D inside the prose, S no, L = PDF on legis.iowa.gov | possible |
| KS | https://www.governor.ks.gov/newsroom/executive-orders/ | — | — | blocked (403 Access Denied, robots.txt also 403) | no | — | leave out: blocked |
| KY | https://web.sos.ky.gov/execjournal/jrnl.aspx (Secretary of State Executive Journal; governor.ky.gov list returns 404) | search form (ASP.NET, session id in the URL) | from 2003 | no robots.txt | no | search results only | leave out: postback search form, no list |
| LA | https://doa.la.gov/doa/osr/executive-orders/ (Office of State Register) | html-list (`<p><a docx>JML 26-01 - Title</a>`) | current year on one page; older years under an Archives tab | no robots.txt | no | N+T, D no, S no, L = DOCX | possible |
| ME | https://www.maine.gov/governor/mills/official_documents | — | — | blocked (CloudFront 403 on www.maine.gov, including robots.txt) | no | — | leave out: blocked |
| MD | https://governor.maryland.gov/official-actions/executive-orders | html-list (`div.maryland-listing-item__container`) | `?instance_overrides_key=…&page=N` (opaque key); Moore 2023-2026 | allowed | no | N inside the title ("EO# 01.01.2026.08"), T, D (div.maryland-listing-item__date), S partly in the title ("Rescission of ..."), L = PDF (`/media/NNN`) | possible |
| MA | https://www.mass.gov/massachusetts-executive-orders | — | — | blocked (403 "Not allowed", robots.txt also 403) | no | — | leave out: blocked |
| MI | https://legislature.mi.gov/Laws/ExecutiveOrders (Legislative Council; the governor's michigan.gov page loads its list with JS) | html-table (`table.table-striped`) | GET form `?year=YYYY`, 1993-2026, one page per year | no robots.txt | no | N (a "E.O. NO. 2026-1"), T (second td), D no, S no, L = PDF (`/Home/GetObject?objectName=2026-EO-01`) | good candidate (no date column) |
| MN | https://mn.gov/governor/newsroom/executive-orders/index.jsp | — | — | blocked (redirects to a Radware bot CAPTCHA) | no | — | leave out: blocked |
| MS | https://www.sos.ms.gov/communications-publications/executive-orders | — | — | blocked (Cloudflare 403 "Attention Required"); governorreeves.ms.gov has no list (404) | no | — | leave out: blocked |
| MO | https://governor.mo.gov/actions/executive-orders (also SOS per year: https://s1.sos.mo.gov/library/reference/orders/2026) | html-list (Drupal `div.views-row`) | `?page=N`; SOS index back to 1980 | allowed | no | N (a "Executive Order 26-20"), T = description text, D (`time[datetime]`), S in prose ("26-19 is rescinded"), L = HTML full text on sos.mo.gov | good candidate |
| MT | https://gov.mt.gov/Documents/GovernorsOffice/executiveorders/ | html-list (Bootstrap `div.card`: h2 a, h3, p) | one page; about 2014-2026 | none (robots.txt path returns an HTML page) | no | T (h2 a), N (h3 "Executive Order 11-2026"), D (p), S no, L = PDF (`View?doc=EO112026.pdf`) | good candidate |
| NE | http://govdocs.nebraska.gov/docs/pilot/pubs/eoindex.html (Nebraska Library Commission; governor.nebraska.gov has no index) | html-table | one page; about 310 rows, 1991-2026 with gaps | allowed (Crawl-delay 2 applies only to bingbot) | no | N (td a "26-25"), T (td a), D (td "10/15/26"), S no, L = PDF (`eofiles/26-25.pdf`) | good candidate |
| NV | https://www.gov.nv.gov/executive-actions/executive-orders/2026-executive-orders/ (one page per year, 2023-2026) | html-list (`h2` "Executive Order 2026-005" + `ul li a[title]`) | one page per year | allowed | no | N, T, D no, S no, L = HTML detail | possible |
| NH | https://www.governor.nh.gov/news-and-media/executive-orders | — | — | blocked (Akamai 403, robots.txt also 403) | no | — | leave out: blocked |
| NJ | https://www.nj.gov/infobank/eo/057sherrill/approved/eo_archive.shtml (one page per governor; index at https://www.nj.gov/infobank/eo/ back to Hughes, 1962) | html-table (`table#eo`) | one page per governor | allowed | no | N (td a), T (td), D (td "Date Issued"), S no, L = PDF | good candidate |
| NM | https://www.governor.state.nm.us/about-the-governor/executive-orders/ | html-list (`p.eo-entry > a[pdf]` + next `p` holds the title) | one page; about 577 PDFs, 2019-2026 | allowed | no | N, T, D no, S no, L = PDF | possible |
| NY | https://www.governor.ny.gov/executiveorders | html-list (Drupal `article.node--type-executive-order`) | `?page=N` (about 24 pages); Hochul 2021-2026; separate `/past-executive-orders` page | allowed | no | N+T (h3.content-title "No. 65: ..."), D (div.content-dates), S no, L = HTML detail plus PDF download | good candidate |
| NC | https://governor.nc.gov/news/executive-orders | html-table (Drupal `tr.nc-doc-row`) | `?page=N` (about 9 pages); Stein 2025-2026 plus archives | allowed | no | N+T (td.views-field-name a), D (`time[datetime]`), S no, L = HTML detail | good candidate |
| ND | https://www.governor.nd.gov/executive-orders | html-list (`li[data-list-item-id]`: `<strong>2026-07.1</strong> - <a pdf>title</a>`) | one page; about 2016-2026 | allowed | no | N, T, D no, S partly in the title, L = PDF | possible |
| OH | https://governor.ohio.gov/media/executive-orders | — | — | blocked (every path, including / and robots.txt, returns a 404 error page to this User-Agent) | no | — | leave out: blocked |
| OK | https://execleg.sos.ok.gov/ExecOrders.html (linked from oklahoma.gov/sos) | JS app (`assets/orders.js`) | — | disallowed: `User-agent: *` / `Disallow: /` | no | — | leave out: robots.txt disallows everything, and the list is built with JS |
| OR | https://www.oregon.gov/gov/Pages/executive-orders.aspx | JS-rendered SharePoint (no orders in the HTML) | — | allowed | no | — | leave out: JS only (a SharePoint list API might work; not checked) |
| PA | https://www.pa.gov/agencies/oa/policies (the Executive Orders accordion links to a Coveo search) | JS search (Coveo) | — | allowed | no | — | leave out: JS search only (PDF URLs follow a pattern: `/content/dam/copapwp-pagov/en/oa/documents/policies/eo/YYYY-NN.pdf`) |
| RI | https://governor.ri.gov/executive-orders | — | — | blocked (Cloudflare "Just a moment" challenge) | no | — | leave out: blocked |
| SC | https://governor.sc.gov/executive-branch/executive-orders | html-list (`<p>`: "2026-26 Official (PDF) \| Text Alternative (PDF) - note") | one page; about 958 PDFs, 2017-2026 | allowed | no | N (link text), T only in the PDF filename, D in the filename (YYYY-MM-DD), S partly in the note ("Repealing ..."), L = PDF | possible |
| SD | https://sdsos.gov/general-information/executive-actions/executive-orders/search/ | html-table (one `table` per year under `h2.blue_box_header`) | one page, 2020-2026 (older years through `Default.aspx` search) | allowed | no | N (td 1), D (td 2, YYYYMMDD filed), T (td 3 a), S no, L = PDF | good candidate |
| TN | https://sos.tn.gov/publications/services/executive-orders-governor-bill-lee | — | — | blocked (CloudFront 403, robots.txt also 403) | no | — | leave out: blocked |
| TX | https://gov.texas.gov/news/category/executive-order | JS-rendered news list (no items in the HTML) | — | allowed | no | — | leave out: list built with JS (fallback: the governor section of the weekly Texas Register on sos.texas.gov) |
| UT | https://governor.utah.gov/executive-orders/ | html-list (`li`: "May 29, 2026: `<a pdf>title</a>`") | one page; Cox 2021-2026 | allowed, Crawl-delay 10 | no | N no, T, D (sometimes without the year), S no, L = PDF | possible |
| VT | https://governor.vermont.gov/document-types/executive-orders | html-list (Drupal `div.views-row article[about^=/document/executive-order-no-]`) | `?page=N` (about 9 pages); Scott 2017-2026 | allowed | no | N (h2 "EXECUTIVE ORDER NO. 05-26"), T no (only in the slug), D (div.field--name-field-date), S no, L = HTML detail | possible |
| VA | https://www.governor.virginia.gov/executive-actions/ | html-list (`p.eoselect` / `p.edselect`: `<a pdf>EO-22 Title</a> ~<em>date</em>`) | one page; Spanberger 2026 (earlier governors on archive pages) | allowed | no | N+T, D (em), S no, L = PDF | good candidate (`edselect` rows are Executive Directives) |
| WV | https://governor.wv.gov/executive-orders | html-list (`p`: `<a>Executive Order 1-25:</a> title (1/14/2025)`) | one page; Morrisey 2025-2026 | allowed | no | N, T, D in parentheses, S no, L = PDF on apps.sos.wv.gov (`readpdf.aspx?DocID=`) | possible |
| WI | https://evers.wi.gov/Pages/Newsroom/Executive-Orders.aspx | html-table (SharePoint list view, `td.ms-vb2`) | one page; about 340 rows, Evers 2019-2026 | no robots.txt | no | N+T ("Gov. Evers Executive Order #303: ..."), L = PDF (URL column), D (Date column, `nobr`), Year column, S no | good candidate (SharePoint markup is brittle) |
| WY | https://governor.wyo.gov/state-government/executive-orders | JS SPA (Vite, empty `#app`) | — | none (robots.txt path returns the SPA HTML) | no | — | leave out: JS only |
| DC | https://mayor.dc.gov/page/mayors-orders | — | — | blocked (403 Access denied); https://www.dcregs.dc.gov/ has a Mayor's Orders search (ASP.NET) | no | — | leave out: blocked, search only |
| PR | https://www.estado.pr.gov/ordenes-ejecutivas | html-list (Webflow CMS `div.w-dyn-item > div.document-card-3.ordenes`) | Webflow pager `?75a730f5_page=N`, 50 per page; 1996-2026 | allowed | no | N (`[fs-cmsfilter-field=Name]` "OE-2026-052"), S (`[fs-cmsfilter-field=Status]`: Activa / Derogada / Enmendada), D (div.fecha-3 "10/5/26"), T (div.titulo-2), L = PDF on docs.pr.gov | good candidate (the only source with a status field) |

## Consequence

- Federal and Washington orders appear on the public site after the first `orders-start` run; until then the list says no orders are on file.
- A state's adapter added later needs only a parser, a fixture, a `LOADERS` entry, an `ADAPTERS` name and a freshness target. The table and pages already take any jurisdiction.
- An order's status is only as current as its source. A federal order revoked by a new one shows as rescinded once the Federal Register adds the note to the old order, usually within days.
- After deploy, dispatch the worker-job workflow with `orders-start`, then check `orders-status`.
