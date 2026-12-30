# Fast-adapter survey: AK, HI, WY, ND, SD, NE, KS, OK, TX

Fetched 2026-11-26 (about 5-7 PM PT) with UA `Kestrel/0.1 (+https://example.invalid/bot)`. Every state is in interim now, so I could not measure posting lag live. Lag figures come from timestamps in the data. "(unverified)" means the point is from memory.

## AK Alaska

1. **Sources**
   - BASIS public REST API, keyless: `https://www.akleg.gov/publicservice/basis/{bills|members|committees|sessions}?session=34&json=true`. The query goes in headers: `X-Alaska-Legislature-Basis-Version: 1.4` and `X-Alaska-Legislature-Basis-Query: bills;actions;startdate=YYYY-MM-DD` (the includes are Sponsors, Actions, Subjects, Versions, Fiscalnotes, Votes). Docs: `https://www.akleg.gov/basis/BasisPublicServiceAPI.pdf`, and a test page at `/apptester.html`.
   - **Change list:** the Actions include accepts `date`, `startdate` and `enddate`. Verified: `startdate=2026-05-01` returned `X-Alaska-Query-Count: 203` bills, each with StatusDate.
   - Votes are an include (`bills;votes`). Journals are an include under sessions (date constraints).
   - Fallback: the per-bill page `akleg.gov/basis/Bill/Detail/34?Root=HB 1` (unverified).
2. **Posting speed:** unknown. The API reads the live BASIS database, so actions should appear the same day (unverified). StatusDate is a date only, with no time.
3. **robots.txt:** Cloudflare-managed. `User-agent: *` / `Content-Signal: search=yes,ai-train=no,use=reference` / `Allow: /`. Only AI training bots are blocked. The paths we need are allowed.
4. **Cost:** 1 request per poll (actions with startdate=today), then 1-2 requests per changed bill (actions+votes in one query header). The 34th Legislature has about 600-700 bills and resolutions (unverified). Quiet poll: 1 s. A burst of 100 bills: about 100-200 s, or fewer, because one query can return many bills.
5. **Freshness:** about 5 min.
6. **Ease: 5.** Documented keyless API with a date-constrained change query. JSON is available.
7. **Calendar:** annual, mid-January to mid-May (121-day limit), part-time. The 35th Legislature starts January 2027 (session=35).
8. **Notes:** it is behind Cloudflare, but our UA worked. Bill numbers are space-padded (`"HB   1"`).

## HI Hawaii

1. **Sources**
   - `www.capitol.hawaii.gov` and `capitol.hawaii.gov` returned a **Cloudflare block page ("Sorry, you have been blocked", 403)** for our UA, even on robots.txt.
   - `https://data.capitol.hawaii.gov/` serves the same ASP.NET app and is reachable. Its robots.txt allows all.
   - **Status reports (diffable change list):** `/advreports/advreport.aspx?year=2026&report=deadline&active=false&rpt_type=&measuretype=hb` (also `sb`, `hr`, `hcr`, `sr`, `scr`, `gm`). One page lists every measure with its latest status line and date. The HB page was 6.1 MB and took 6.5 s. `active=true` limits it to measures with action this year. Other reports cover crossover and final reading.
   - Per-bill page: `/session/measure_indiv.aspx?billtype=HB&billnumber=328&year=2026`. It has the full status history, and committee and floor votes appear inline as text ("5 Ayes: Representative(s) ...; Ayes with reservations: none; Noes: none; and 1 Excused: ..."). So the roll calls have names.
   - RSS: `/rss.aspx` explains the feeds, but I could not find the feed URLs in the HTML (unverified). Order of the Day: `/session/od.aspx?date=today`. Upcoming hearings: `/session/upcominghearingsfiltered.aspx`.
2. **Posting speed:** the status lines carry dates only. Same day (unverified).
3. **robots.txt (data.capitol.hawaii.gov):** `User-Agent: *` / `Allow: /` / `Disallow: /*.axd` (plus the WebResource and ScriptResource lines). SiteimproveBot gets `Disallow:/*.htm$`. Our paths are allowed. The www robots.txt could not be read because of the Cloudflare 403.
4. **Cost:** a poll is about 2-4 report pages (HB and SB, plus resolutions when needed), roughly 12 MB, then a diff of the "last status" lines. Each changed bill costs 1 request. Quiet poll: about 4 requests, roughly 15-20 s of transfer. A burst of 100 bills: about 2 min. A biennium has about 3,000+ HB, 3,000+ SB and about 1,500 resolutions (unverified; the HB report had about 3,700 measure links).
5. **Freshness:** about 15 min. The heavy report page argues against polling faster.
6. **Ease: 3.** HTML scraping with no API, but the one-page status report acts as a change list and the votes are inline. The main host blocks us.
7. **Calendar:** annual, mid-January to early May (60 legislative days), part-time. Biennium 2025-26; the 2027 session starts January 2027.
8. **Notes / blockers:** the Cloudflare WAF blocks our UA on www. Ask the LRB or the webmaster before relying on `data.` (it may be an unofficial alias). The heavy pages are ASP.NET WebForms.

## WY Wyoming

1. **Sources**
   - Keyless JSON/OData API at `https://api.wyoleg.gov` (found in the wyoleg.gov Angular bundle).
   - **Change list:** `GET /v1/odata/BillInformations?select=billNum,lastActionDate,lastAction,billStatus&filter=Year eq 2026 and SpecialSessionValue eq null`. Verified: 335 bills in 67 KB, 0.24 s. Add `and lastActionDate ge <date>` to get changes.
   - **Per bill (everything):** `GET /v1/odata/BillReferences?year=2026&billNumber=HB0002&expand=substituteBills,vetoes,amendments`. It returns billActions (statusDate with time, e.g. `2026-03-05T20:08:04Z`), **rollCalls with names** (voteDate `2026-02-10T14:45:40Z`, yesVotes and noVotes lists), amendments, sponsors, versions and fiscal notes.
   - Older API documented at `https://lsoservice.wyoleg.gov/Help`. Its `wyoleg.gov/LsoService/api/...` paths now return 404, and `web.wyoleg.gov/LsoService` timed out.
2. **Posting speed:** actions and roll calls carry timestamps to the second. Same hour (unverified).
3. **robots.txt:** wyoleg.gov, web.wyoleg.gov, lsoservice.wyoleg.gov and api.wyoleg.gov all return **404 (no robots.txt)**, so everything is allowed.
4. **Cost:** 1 list request per poll, plus 1 request per changed bill. A session has about 335 bills (2026 budget session) to about 550 (general session). Quiet poll: 1 s. A burst of 100 bills: about 100 s. A full re-crawl takes about 6-9 min.
5. **Freshness:** about 5 min. lastActionDate is a date, so the adapter would also diff `lastAction` text.
6. **Ease: 5.** Clean keyless JSON with names in the roll calls. The API is undocumented, so it may change without notice.
7. **Calendar:** annual. General session in odd years (about 40 days, January to March). Budget session in even years (about 20 days, February to March). Part-time.
8. **Notes:** no bot wall seen.

## ND North Dakota

1. **Sources**
   - Static HTML per bill under `https://ndlegis.gov/assembly/69-2025/regular/`: `bill-overview/bo1001.html`, `bill-actions/ba1001.html`, `bill-hearings/bh1001.html`. The actions page has **roll calls inline with names and time** ("Passed in House 02/20/2025 01:37 PM 83 Yeas B. Anderson ...") and links to journal page PDFs (`journals/hr-dailyjnl-01.pdf#Page145`).
   - Lists: `documents/bill-download.html` (an index of bill links, not a bulk file), `/2025-26-bills-and-resolutions`, and `calendar-reports/hr-calendar-01.html`.
   - No change list, RSS or API found. `/assembly/69-2025/regular/bill-index` returned 403 at `/prod/...`.
2. **Posting speed:** the roll calls carry minute timestamps. Same day (unverified).
3. **robots.txt (ndlegis.gov):** Drupal default. `User-agent: *`, then Disallow `/core/`, `/profiles/`, `/admin/`, `/search/`, `/user/*`, `/node/add/`. `/assembly/` is allowed. No Crawl-delay.
4. **Cost:** no change list, so a full crawl is needed: about 1,000 bills x 1 actions page = about 17 min per pass at 1 req/s. Possible optimisation: watch the daily calendar and journal index first, then fetch only the bills listed on that day's calendar (about 50-100 per day).
5. **Freshness:** about 20 min for a full pass, or about 5 min if it is driven by the calendar.
6. **Ease: 3.** Static, easy-to-parse HTML with roll calls inline, but no change feed.
7. **Calendar:** **biennial**, odd years only, January to April (80-day limit), part-time. The 70th Assembly starts January 2027 (path will be `70-2027`, unverified).
8. **Notes:** none.

## SD South Dakota

1. **Sources**
   - Keyless JSON API behind sdlegislature.gov (the same API the Vue SPA uses):
     - `GET /api/Sessions`: the 2026 session is SessionId 71 (CurrentSession), and 2027 is 174.
     - `GET /api/Bills/Session/71`: 666 bills in 337 KB, with no last-action field.
     - `GET /api/Bills/ActionLog/{BillId}`: actions with `ActionDate` (with time) and an embedded `Vote` {VoteId, Yeas, Nays}.
     - `GET /api/Votes/{VoteId}`: RollCalls with names ("Vote1":"Yea").
     - Documents sitemap: `/api/Documents/Index/Sitemap.xml`.
   - No change list found. `/swagger` is just the SPA shell.
2. **Posting speed:** ActionDate has a time (e.g. `2026-03-09T14:00:00-05:00`). Same day (unverified).
3. **robots.txt:** `User-agent: *` disallows only browser logos and `/pdfviewer`. mylrc.sdlegislature.gov has `Disallow:` (empty). `/api/` is allowed.
4. **Cost:** no change list, so each poll costs 1 list + 666 ActionLog requests, about 11 min. Each changed vote costs +1. The sitemap's lastmod could act as a change hint (unverified).
5. **Freshness:** about 15 min.
6. **Ease: 4.** Clean keyless JSON with named roll calls. Change detection costs one request per bill.
7. **Calendar:** annual, January to March (about 38-40 days), part-time.
8. **Notes:** the site is JS-only for people, but the API is plain JSON.

## NE Nebraska

1. **Sources**
   - HTML only. Per bill: `https://nebraskalegislature.gov/bills/view_bill.php?DocumentID=63306` (history, amendments, links to votes). Per vote: `/bills/view_votes.php?KeyID=14289` (named recorded vote, stage, date).
   - Daily: `/calendar/agenda.php` (floor agenda), `/calendar/dayview.php?day=YYYY-MM-DD`, and journal PDFs `/FloorDocs/109/PDF/Journal/r2day59.pdf`.
   - No RSS or API found. `bills/search_by_date.php`, which would be the natural "changed on date" list, is disallowed.
2. **Posting speed:** unknown. Votes appear as view_votes pages, probably the same day (unverified).
3. **robots.txt:** `User-agent: *` / `Disallow: /trans/search.php` / `Disallow: /bills/search_by_date.php` / `Disallow: /bills/search_by_introducer.php` / **`Crawl-delay: 3`**. view_bill and view_votes are allowed.
4. **Cost at the 3 s crawl delay:** a full crawl is about 1,500 LBs per biennium x 3 s = about 75 min. Driven by the agenda: fetch the day's agenda and dayview pages, then only the bills on them (about 30-80 per day), which takes about 2-4 min.
5. **Freshness:** about 15 min driven by the agenda, or about 75 min for a full pass.
6. **Ease: 2.** HTML only with crawl-delay 3, and robots blocks the date-based change list.
7. **Calendar:** annual and unicameral (nonpartisan). January to June in odd years (90 days), January to April in even years (60 days). The 110th Legislature starts January 2027.
8. **Notes:** consider asking the Clerk whether search_by_date may be used.

## KS Kansas

1. **Sources**
   - The site moved to `kslegislature.gov` (new Django site; `.org` redirects there).
   - **Keyless JSON API (whole session in one call):** `https://kslegislature.gov/li/api/v13/rev-1/bill_status/` returned 7.98 MB with 1,522 measures for 2025-26. Each measure has HISTORY entries with `occurred_datetime` (to the second), `session_date`, `action_code`, `journal_page_number` and `status`. There is a top-level `revno` (877182). The per-bill form is `.../bill_status/SB1`.
   - RSS/Atom (new site): `/feeds/rss/bills/`, `/feeds/atom/bills/`, per measure `/feeds/atom/measure/SB9/`, and action-code feeds `/feeds/atom/events/?action_codes=...&chamber=house`. Without codes, the events feed is empty.
   - Votes: `/b2025_26/votes/` (explorer page, loads via htmx from `/b2025_26/votes/fragment/`). Floor status (live): `/b2025_26/chamber-status/bar/` (polled every 60 s).
2. **Posting speed:** occurred_datetime is stamped to the second, which suggests near real time (same hour, unverified). Vote lag unknown.
3. **robots.txt:** `kslegislature.gov/robots.txt` returns 404 (none), so everything is allowed. It is behind Cloudflare, but our UA worked.
4. **Cost:** 1 request (8 MB) per poll gives every action, and diffing it finds the changes. Each changed vote costs about 1-2 more requests. Quiet poll: 1 request, about 3-5 s of transfer. A burst of 100 bills: still 1 request plus the votes. Alternatively, use the per-measure Atom feeds.
5. **Freshness:** about 5 min. Watch the bandwidth: 8 MB x 12 per hour, about 100 MB/h. Use the action-code Atom feeds to trigger instead.
6. **Ease: 5.** One keyless JSON dump with timestamped actions, plus Atom feeds.
7. **Calendar:** annual, mid-January to May (veto session in late April), part-time. The 2027-28 biennium path will be `b2027_28`.
8. **Notes:** the API path is legacy (`/li/api/v13`) on a rebuilt site, so it could be retired. Confirm with KLISS.

## OK Oklahoma

1. **Sources**
   - `oklegislature.gov` `BillInfo.aspx?Bill=HB1001` (history, versions, votes as PDFs under `/cf_pdf/`). There is also an advanced search and `welcome.htm` bill tracking reports (unverified). The legacy host `webserver1.lsb.state.ok.us` serves the same robots.txt.
   - Chamber sites: `okhouse.gov` (Next.js, no robots.txt) and `oksenate.gov` (Drupal, robots allows content). I found no bill API on either (unverified).
   - No FTP or bulk file found.
2. **Posting speed:** unknown. Vote PDFs appear the same day (unverified).
3. **robots.txt (www.oklegislature.gov):** `User-agent: *` ... **`Disallow: /`**, plus `/cf_pdf/`, `/*.pdf$`, `/search/`. Only Googlebot, Bingbot, DuckDuckBot and facebook are `Allow: /`. **Our agent is blocked from the whole site.**
4. **Cost:** not applicable while robots blocks it. If we were allowed: about 3,000 measures per year, a full crawl of about 50 min plus vote PDFs.
5. **Freshness:** not achievable within the rules (Open States only).
6. **Ease: 1.** robots disallows all generic agents, and the votes are PDFs.
7. **Calendar:** annual, early February to the last Friday in May, part-time.
8. **Notes:** we would have to ask the Legislative Service Bureau (webmaster@oklegislature.gov) for permission or a feed.

## TX Texas

1. **Sources**
   - **Anonymous FTP** `ftp://ftp.legis.state.tx.us/bills/<session>/` (90R is live now; prefiling began 11/9/2026).
     - `billhistory/house_bills/HB00100_HB00199/HB 101.xml` is per-bill XML: actions with dates, a `lastUpdate` attribute, committee status with aye/nay counts, companions, and version links.
     - **Change lists:** `billhistory/history.xml` (rewritten daily at 2:00 AM) and `billhistory/history_periodic.xml` (stamped 11-26-26 07:00 PM, so it refreshes about hourly). Both are empty `<bills />` today (Thanksgiving, interim). Directory mtimes show hourly batches on busy days (HB folders updated at 10 AM, 11 AM, 12 PM and 5 PM on 11/9).
     - Also `billtext/`, `analysis/`, `fiscalnotes/`, `witlistbill/` and `reports/` (housefiled.htm, filedbydate/, passed.htm), all refreshed nightly.
     - FTP journals stop at 83R (2013).
   - RSS: `https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=todaysfiledhouse` (also `todaysfiledsenate`, `todaysbilltext`, `todaysbillspassed`, `upcomingmeetingshouse`, `upcomingcalendarshouse`, and others).
   - Roll calls: record votes are only in the House and Senate journals (`journals.house.texas.gov`, `journals.senate.texas.gov`, Angular SPAs). Per-bill XML has committee vote counts only.
2. **Posting speed:** action XML refreshes about hourly (FTP mtimes), with a full nightly rebuild at 2 AM. Record votes come next day with the journal (unverified).
3. **robots.txt (capitol.texas.gov):** `User-agent: *`, Disallow `/BillLookup/`, `/Reports/`, `/Search/`, `/TLODOCS/`, `/MyTLO/Login/`, `/MyTLO/Alerts/`, `/MyTLO/Billlist/`, `/MyTLO/Search/`, `/TLOWebServices/`, and others. `/MyTLO/RSS/` is allowed. FTP has no robots, but its Acceptable Use file says TLC **wants data firms to use FTP and stop mining the website**, and will block those who keep scraping. The journal hosts return the SPA for /robots.txt, so there is no real robots file.
4. **Cost:** 1-2 requests per poll (history_periodic.xml, plus a directory listing if needed), then 1 XML per changed bill. Quiet poll: 2 s. A burst of 100 bills: about 100 s. A session has about 9,000+ bills and resolutions (unverified). A full FTP re-crawl is about 2.5 h.
5. **Freshness:** about 1 h for actions (bound by the hourly periodic file). Votes take a day.
6. **Ease: 4.** An official bulk XML with hourly and daily change files, which TLC encourages. It loses a point for hourly granularity and votes only in journals.
7. **Calendar:** **biennial**, odd years, second Tuesday in January to late May (140 days), plus called sessions. Part-time.
8. **Notes:** FTP only (no FTPS). The filenames contain spaces (`HB 101.xml`). The empty change file needs a test with fixtures from the January session.

## Summary table

| Code | Best source | Change list? | Actions lag | Votes lag | robots OK? | Freshness | Ease |
| --- | --- | --- | --- | --- | --- | --- | --- |
| AK | BASIS REST API (header queries, JSON) | Yes (actions startdate) | same day (unverified) | unknown | Yes | 5 min | 5 |
| HI | data.capitol.hawaii.gov status reports + measure pages | Diff of a one-page report | same day (unverified) | same day, inline text | Yes on data.; www is Cloudflare-blocked | 15 min | 3 |
| WY | api.wyoleg.gov OData | Yes (filter lastActionDate) | timestamped, same hour (unverified) | timestamped, in API | Yes (no robots) | 5 min | 5 |
| ND | ndlegis.gov static bill-actions HTML | No (calendar-driven) | same day (unverified) | inline with names and time | Yes | 5-20 min | 3 |
| SD | sdlegislature.gov /api JSON | No (1 req per bill) | timestamped, same day (unverified) | /api/Votes, named | Yes | 15 min | 4 |
| NE | view_bill / view_votes HTML | No (date search disallowed) | unknown | same day (unverified) | Yes, Crawl-delay 3 | 15-75 min | 2 |
| KS | /li/api/v13 bill_status dump + Atom feeds | Full dump per call; Atom per measure | timestamped to the second | unknown (votes HTML) | Yes (no robots) | 5 min | 5 |
| OK | none usable | No | unknown | PDFs | **No (Disallow: /)** | Open States only | 1 |
| TX | FTP billhistory XML + history_periodic.xml | Yes (hourly and daily files) | about 1 h | next day (journals, unverified) | Yes (FTP is the endorsed channel) | 1 h | 4 |
