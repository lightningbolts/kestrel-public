# Fast-adapter source survey: South (OH, KY, TN, MS, AL, GA, FL, SC, NC)

Surveyed 2026-11-26 with UA `Kestrel/0.1 (survey)`, a few requests per host. "Verified" means I saw it in a response today. "(unverified)" means it comes from memory or a search snippet. Bill counts are verified where a number is given without a qualifier.

## OH Ohio

1. **Sources**
   - Keyless JSON API ("SOLAR API"): `https://search-prod.lis.state.oh.us/api/v2/`. The GA index `.../api/v2/general_assembly_136/` links legislation, committees, meetings, journals, calendars, legislative_days and cmtedays (verified).
   - All legislation in one request: `.../general_assembly_136/legislation/`. It returned 2,688 measures as 6.2 MB in 5 s. Each row has a `revno` (a global, increasing revision number) and the current version (verified).
   - Per bill: `.../legislation/hb15/` gives every version with dates (signed, effective) and PDF/HTML links. `.../legislation/hb15/actions/` gives actions with exact timestamps (`occurred: 2025-04-30T19:32:59-04:00`), action codes and committee, **plus `yeas`/`nays` member-ID lists** for floor votes. `/meetings/` and `/amendments/` also exist (verified).
   - Hearings: `.../committees/meetings/` and pending House/Senate meetings by date (linked from the index).
   - Journals list (`.../journals/house/`, 180 entries) and legislative days (planned days included).
   - No change list or "since" filter found. `/status/`, `/votes/` and `/history/` return 404.
2. **Posting speed:** actions carry the exact minute of the floor action. The House journal for 2026-11-24 was listed by 11-26. The site's own pages read this API. Likely same day (unverified beyond that). The API sends `Cache-Control: max-age=60`.
3. **robots.txt:** `search-prod.lis.state.oh.us` and `www.legislature.ohio.gov` both send `User-agent: * / Disallow:` (allow all). No Crawl-delay. OK.
4. **Cost at 1 req/s:**
   - A quiet poll is 1 request: the legislation list (5 s), diffed on `revno` to find new bills and versions. Add 2 requests for the journal and meeting lists.
   - Actions need one `/actions/` request per bill, so finding new actions means rotating through all bills: 2,688 requests, about 45 min per full pass. Skip enacted and dead bills, and recrawl only on session days.
   - A 100-bill burst is about 100 s extra.
5. **Freshness:** about 5 min for new bills and versions; 30-45 min for actions and votes (rotation). It could be faster if we prioritize bills on that day's calendar or committee agendas.
6. **Ease: 4.** Clean keyless JSON, with votes included in actions. The only gap is the lack of an action change list.
7. **Session:** biennial General Assembly (136th: 2025-2026). It meets year-round, part-time in practice, with heavy spring and fall activity.
8. **Notes:** member IDs in votes look like `rep_king_angela_1`. Map them with `/legislators/`. The API is not documented publicly as far as I saw.

## KY Kentucky

1. **Sources** (all static HTML on `apps.legislature.ky.gov/record/26rs/`)
   - Change lists:
     - `proceedings_House.html` and `proceedings_Senate.html`: the latest day's bills introduced, referred, reported, passed and so on, grouped by action (verified).
     - `bills_and_amendments_by_date.html`: amendments filed, by date (verified).
     - `committee_votes_House.html` and `committee_votes_Senate.html`.
     - `two_readings_*`, `for_concurrence.html`, `passed_both_houses.html`, `enrolled.html`, `vetoed.html`.
   - Bill lists: `house_bills.html` (939 HBs in 2026), `senate_bills.html`, resolution lists.
   - Per bill: `hb1.html` gives the last action, actions, versions, amendments and sponsors.
   - Votes: `hb1/vote_history.pdf`, one PDF per bill listing each roll call (RCS#, date, time, yeas/nays). Vote-modification PDFs are also available.
   - Daily Legislative Record as PDF/DOCX (`record(15-4-2026).pdf`).
   - RSS: none found on the official site (search found only LegiScan).
2. **Posting speed:** the record says it is "updated as needed for the session" and carries a site-wide "Last updated: 11/16/2026 9:31 AM" stamp. During session it is likely the same day (unverified). The vote PDF shows the roll call time (3:19 PM).
3. **robots.txt:** `legislature.ky.gov` disallows only `/_Layouts/ /SiteAssets/ /Lists/ /_catalogs/ /WorkflowTasks/`. `apps.legislature.ky.gov/robots.txt` returns 404 (no rules). OK.
4. **Cost:**
   - A quiet poll is 2 proceedings pages plus 2 committee-vote pages: 4 s.
   - A changed bill costs 1 page plus 1 vote PDF when it had a floor vote.
   - 100-bill burst: about 200 s. Session size is about 2,000 measures (unverified), so a full recrawl is about 35 min.
5. **Freshness:** about 10-15 min during session.
6. **Ease: 3.** Static HTML with daily change pages, but votes are PDF only.
7. **Session:** annual, part-time. 30 days in odd years (Jan-Mar) and 60 days in even years (Jan-mid Apr). 2026 RS adjourned April 15, 2026.
8. **Notes:** the session folder is a code (`26rs`). Proceedings pages appear to show only the latest day, so poll before the next day replaces them. IIS serves no Last-Modified on bill pages.

## TN Tennessee

1. **Sources:** `wapp.capitol.tn.gov/apps/BillInfo/...` bill pages, `capitol.tn.gov` calendars and session pages, and a "My Bills" RSS tracker (forum mention, unverified). No official API or bulk file found. LegiScan and Plural are third-party and not allowed.
2. **Posting speed:** unknown. Same day (unverified).
3. **robots.txt** (identical on `wapp.capitol.tn.gov` and `www.capitol.tn.gov`): named bots (Googlebot, Bingbot, Slurp, DuckDuckBot, ia_archiver, archive.org_bot, SiteimproveBot) get `Allow: /`, then `User-agent: *` / `Disallow: /`. **A generic `Kestrel/` agent is blocked from everything.**
4. **Cost:** not applicable while robots blocks us.
5. **Freshness:** none unless we get permission. Stay on Open States.
6. **Ease: 1.** Robots blocks all non-listed agents.
7. **Session:** biennial General Assembly (114th, 2025-2026). Annual part-time sessions, Jan to about late April.
8. **Notes:** the only route is to ask the TN Office of Legislative Information Services for permission or an allow-listing. Add that to the asks list.

## MS Mississippi

1. **Sources** (static XML on `billstatus.ls.state.ms.us/2026/pdf/`)
   - **All measures in one file:** `all_measures/allmsrs.xml` is 1.9 MB with 4,116 measures. Each has its last action (`03/17 Approved by Governor`), a history link and a document link. The file header has `DATETIMELASTCHG` (verified).
   - Per bill: `history/HB/HB0001.xml` gives a full action list, committees, code sections, `DATETIMELASTCHG` (06/05/26 at 09:27), and **`ACT_VOTE` links to roll-call PDFs** (`2026/pdf/votes/house/0030003.pdf`) (verified).
   - Also committee, author and code-section XMLs. Bill text is PDF under `/documents/2026/pdf/`.
2. **Posting speed:** timestamps go to the minute (`hh:mm`), and the file is regenerated during the day in session (unverified). The file's Last-Modified is 2026-06-22, which is out of session now.
3. **robots.txt:** `billstatus.ls.state.ms.us/robots.txt` and `www.legislature.ms.gov/robots.txt` both return 404 (no rules). OK.
4. **Cost:**
   - A quiet poll is 1 request (a conditional GET with ETag/Last-Modified is supported). Diff the last action per bill.
   - A changed bill costs 1 history XML plus about 1 vote PDF.
   - 100-bill burst: about 200 s. A full recrawl is 4,116 s (about 70 min), but it is never needed.
5. **Freshness:** about 5 min.
6. **Ease: 5.** One bulk file serves as the change list, with per-bill XML. Votes are PDF only.
7. **Session:** annual, part-time. Jan to early April (90 days; 125 days in the first year of a term).
8. **Notes:**
   - The last-action diff catches only the newest action. Fetch the history XML for the full list when it changes.
   - Vote PDFs need a parser that checks the vote sums.
   - Pages are ISO-8859-1.

## AL Alabama

1. **Sources**
   - ALISON, a Next.js site, sits on a **keyless GraphQL API** at `https://alison.legislature.state.al.us/graphql` (also `gql.api.alison.legislature.state.al.us/graphql`). Introspection is disabled, but the site's JS bundle carries the queries: `bills`, `billModal`, `instrumentHistories`, `rollCallVotes`, `meetings`, `legislativeDays`, `specialOrderCalendars`, and so on (verified).
   - **Change list:** `instrumentHistories(where:{sessionAbbreviation:{eq:"2026RS"}, calendarDate:{gte:"2026-04-08"}})` returned 1,321 history rows with bill, date, body, matter, rollCallNbr, yeas and nays (verified).
   - All bills: `instruments(...)` gives `currentStatus`, `lastAction` and doc URLs. 2026RS has 1,638 instruments.
   - Votes: `rollCallVotes(sessionAbbreviation, body, rollCallNbr)` gives yeas, nays and per-member votes (Y/N/P). It returned a Senate RC 1305 result (verified).
   - Hearings: the `meetings` query.
2. **Posting speed:** history rows carry dates only. ALISON is the clerks' live system, so likely the same hour (unverified).
3. **robots.txt:** `alison.legislature.state.al.us/robots.txt` returns the app HTML (no robots file). The gql host returns 404. No rules, so OK.
4. **Cost:**
   - A quiet poll is 1 query (history since yesterday), plus 1 instruments query for new bills.
   - Changed bills arrive in the same response. Each new roll call costs 1 query.
   - 100-bill burst: about 2 s plus 1 s per roll call (about 100 s). A full recrawl of 1,638 instruments with pagination takes a few requests.
5. **Freshness:** about 5 min.
6. **Ease: 4.** A keyless API with a date-filterable history acts as a change list. It is undocumented, introspection is off, and queries are lifted from the JS, so a site redeploy can break them.
7. **Session:** annual, part-time. 30 legislative days within 105 calendar days. It usually starts in early February (January in election years such as 2026; March in the first year of a term) and runs to about May.
8. **Notes:** the API mixes mutation names (admin) with public queries. Use only public queries. Vote codes are Y, N, P (pass) and A; map Y to Aye.

## GA Georgia

1. **Sources**
   - The Angular SPA `www.legis.ga.gov` sits on a **JSON API at `https://www.legis.ga.gov/api/`**.
   - Token: GET `api/authentication/token?key=<SHA-512 of constants from the site JS, obscureKey and ms>&ms=<epoch ms>` returns a JWT. `obscureKey` is a constant in the public `main.*.js`. Send the JWT as `Authorization: Bearer`. This works (verified). It is not a legislature-issued key, only an anti-scrape obfuscation.
   - `api/sessions`: 2025-2026 Regular is id 1033.
   - `POST api/Legislation/Search/{pageSize}/{page0}` with body `{"sessionId":1033}`, at 250 per page: 5,480 measures. Each row has `status` and `statusDate`. Page size 5000 returns 204. Each page takes about 4 s (verified).
   - `api/Legislation/detail/{id}` gives versions, sponsors, `statusHistory` with timestamps to the second, and votes.
   - **`api/Vote/list/{chamber}/{sessionId}`**: every roll call for a chamber in one request. House has 880 votes with date/time, caption and counts. `api/Vote/detail/{id}` gives member votes (verified for the list).
   - Also daily status reports and calendars (`/documents/house/daily-status`), committees and meetings.
2. **Posting speed:** vote rows carry the vote time (`2026-04-03T00:53`) and status history carries seconds. It looks near real time (same hour), but I could not test it live (unverified).
3. **robots.txt:** `/robots.txt` returns the SPA HTML, so there is no robots file and no rules. OK.
4. **Cost:**
   - A quiet poll is 1 token (cached) plus 2 vote lists plus 22 search pages (about 90 s at 4 s each). Diff status and statusDate.
   - A changed bill costs 1 detail request; a new vote costs 1 Vote/detail request.
   - 100-bill burst: about 90 s plus 100 s plus the votes.
   - Cheaper option: poll the vote lists every 2 min and the search sweep every 10 min.
5. **Freshness:** about 5 min for votes; 10 min for actions.
6. **Ease: 4.** A rich JSON API with a vote change list. The token scheme and obscureKey can change at any deploy, and the API is undocumented.
7. **Session:** biennial General Assembly (2025-2026). 40 legislative days a year, mid-January to early April. Part-time. Special sessions exist (2026EX id 1034).
8. **Notes:**
   - Re-derive the obscureKey from `main.*.js` when the token call fails.
   - `statusDate` in search is date only. Use detail `statusHistory` for times.
   - Chamber codes: 1 = House, 2 = Senate (inferred).

## FL Florida

1. **Sources**
   - Senate per-bill pages `www.flsenate.gov/Session/Bill/2026/100` show the full House and Senate history, versions, analyses, and vote PDFs (`/Session/Bill/2026/100/Vote/SenateVote_s00100__002.PDF`, committee vote record PDFs) (verified).
   - Senate RSS (`/Tracker/RSS`) offers only the Daily Senate Calendar, broadcast schedule and video. **There are no per-bill or action feeds** (verified).
   - Change-ish lists:
     - Online Sunshine daily citator PDFs: `www.leg.state.fl.us/data/session/2026/citator/Daily/senhist.pdf` and `hsehist.pdf` (full bill histories), `stats.pdf`, `govact.pdf` (Governor action). A search snippet says these are "updated 3 times a day" (unverified).
     - Daily calendars (PDF).
   - House: `www.flhouse.gov` bill detail pages. `/api` and `/Sections/Bills/bills.aspx` are disallowed.
2. **Posting speed:** bill pages are same day. The history PDFs are refreshed about 3 times a day (unverified). Vote PDFs appear the same day (unverified).
3. **robots.txt:**
   - `flsenate.gov`: `User-agent: *` with `Disallow: /api/ /API/ /Tracker/Login ... /MobileSite/`, `Allow: /Session/ /Committees/ ...`, **`Crawl-delay: 10`**.
   - `flhouse.gov`: Disallow `/Sections/Bills/bills.aspx`, `/api`, `/LD`, `/Sections/Documents/loaddoc.aspx`, and others.
   - `leg.state.fl.us`: Disallow only `/employees/`.
   - Bill pages and the citator PDFs are allowed.
4. **Cost:**
   - The Senate crawl delay of 10 s puts a full recrawl of about 2,000 bills (unverified count) at about 5.5 h.
   - With the citator PDFs as the change list: 2 PDF requests per poll (multi-MB PDF parsing), then changed bills at 10 s each. A 100-bill burst is about 17 min.
5. **Freshness:** about 1 h at best. In practice it is bounded by the 3-times-a-day citator refresh and the 10 s delay.
6. **Ease: 2.** No feed or API, PDF-based change detection, PDF votes, and a heavy crawl delay.
7. **Session:** annual, 60 days, part-time. January to March in even years and March to May in odd years. Frequent special sessions (2026 had A-F plus organizational).
8. **Notes:** the Senate "Tracker" is a signup-based email service, so skip it. Bill numbers per year: one-year sessions, a new key each year.

## SC South Carolina

1. **Sources**
   - Static per-bill pages `www.scstatehouse.gov/sess126_2025-2026/bills/3001.htm` give status, full action history with journal pages, versions (`prever/3001_YYYYMMDD.htm`) and Word downloads (verified).
   - Lists:
     - `newintro.php` and `sessphp/hintros.php` / `sintros.php` (introduced bills).
     - `currentbill.php?PAGE=CURRENT&chamber=H` (bills printed today).
     - `currentamendment.php`.
     - `actionsearch.php` (POST, search by **action type** and session, with no date field) (verified).
   - Journals as static HTML per day (`/sess126_2025-2026/hj26/...`, unverified path), which carry roll calls.
   - No FTP or bulk download found. Search turned up only LegiScan.
2. **Posting speed:** bill pages are same day (unverified). Journals are next day (unverified).
3. **robots.txt:** `User-Agent:*` with `Disallow:/images/ /jpeg/ /gif/ /dashboard/ /sys/ /query /votehistory /pdfvotehistory.php`. **The roll-call pages (`votehistory.php`, `pdfvotehistory.php`) and `query.php` search are blocked.** Bill pages, `actionsearch.php`, the intro and current lists, and journals are allowed. There is no Crawl-delay. The site is behind Cloudflare.
4. **Cost:** no date-based change list. Poll the intro and current lists (about 4 requests), and rotate bill pages: about 3,500 measures (unverified), so about 1 h per pass. Bill pages are about 260 KB each (they include full text). A 100-bill burst is 100 s.
5. **Freshness:** about 1 h for actions; next day for votes (via journals).
6. **Ease: 2.** Static HTML and no change list. Roll-call pages are blocked by robots, so votes come from journals.
7. **Session:** biennial General Assembly (126th, 2025-2026). Annual part-time sessions, second Tuesday of January to about the second Thursday of May.
8. **Notes:** ask SC LSA whether `votehistory.php` may be crawled, or whether a data export exists. Cloudflare may challenge bursts.

## NC North Carolina

1. **Sources** (documented on `www.ncleg.gov/About/Webservices`; mirrored at `webservices.ncleg.gov/`)
   - **Change list RSS:** `www.ncleg.gov/Legislation/Bills/ChamberActionsByDay/2025/H/06-23-2026/06-26-2026/RSS` returns every House action in a date range, one item per action with bill link and description. It returned 125 items for 4 days (verified). The S version works the same way.
   - Also:
     - `Legislation/Bills/LastActionByYear/2025/RSS`.
     - `FiledByDay`, `FiledBillsFeed`, `InConferenceCommittee`.
     - `Calendars/BillsOnCalendarFeed/2025/H/<date>`.
     - `webservices.ncleg.gov/CalendarList/2025/H/RSS`.
     - `AllActiveCommittees/2025/true`.
     - "Bills With Any Action", "Chaptered", "Pending Governor" feeds.
   - Per bill: `webservices.ncleg.gov/BillHistory/2025/H34/RSS` (verified) and `www.ncleg.gov/BillLookup/2025/H34`.
   - Votes: `www.ncleg.gov/Legislation/Votes/RollCallVoteTranscript/2025/H/17` (linked from bill pages; verified link). There is also a votes index at `/Legislation/Votes`.
2. **Posting speed:** action items carry dates only (midnight pubDate). Feeds are generated live (channel pubDate is the request time). Actions are same day (unverified).
3. **robots.txt:**
   - `www.ncleg.gov`: `User-agent: *`, `Disallow: /WHPTest/ /Ethics/`, **`Crawl-delay: 2`**. Paths are allowed, but we can make at most 0.5 req/s there.
   - `webservices.ncleg.gov/robots.txt` returns 404 (no rules).
4. **Cost:**
   - A quiet poll is 2 RSS requests (H and S, today's range) at a 2 s delay, about 4 s.
   - A changed bill costs 1 BillHistory RSS (webservices host, 1 s) plus 1 vote transcript per roll call (www, 2 s).
   - 100-bill burst: about 100 s plus about 2 s per vote.
   - Session size is about 2,500 bills (unverified), but a full recrawl is never needed.
5. **Freshness:** about 5 min.
6. **Ease: 5.** Documented keyless feeds include an action date-range change list.
7. **Session:** biennial (2025-2026). Long session Jan to summer of the odd year, short session from April of the even year. It reconvenes often, and 2025 bills were still moving in June 2026. Part-time.
8. **Notes:**
   - RSS titles contain a .NET anonymous-type string bug (`<>f__AnonymousDelegate0...`). Parse the bill from `link` and `guid` (`H34_155775`, where the suffix is an action id usable for dedup).
   - The session key is the start year (2025).

## Summary table

| Code | Best source | Change list? | Actions lag | Votes lag | robots OK? | Freshness | Ease |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OH | SOLAR JSON API (search-prod.lis.state.oh.us/api/v2) | Partial (bill list by revno; no action list) | same day (timestamped) | same as actions (yeas/nays in actions) | Yes | 5 min versions, ~45 min actions | 4 |
| KY | apps.legislature.ky.gov/record static HTML | Yes (daily proceedings pages) | same day (unverified) | same day, PDF | Yes | 15 min | 3 |
| TN | capitol.tn.gov / wapp (blocked) | No | unknown | unknown | **No** (`*` Disallow /) | n/a | 1 |
| MS | billstatus XML (allmsrs.xml + history XML) | Yes (one bulk last-action file) | same day, minute stamps | same day, PDF | Yes (no robots) | 5 min | 5 |
| AL | ALISON GraphQL (keyless, undocumented) | Yes (instrumentHistories by date) | same day (unverified) | same day, API | Yes (no robots) | 5 min | 4 |
| GA | legis.ga.gov/api JSON (JS-derived token) | Yes for votes (Vote/list); bills via 22-page status sweep | near real time (s timestamps) | near real time | Yes (no robots) | 5-10 min | 4 |
| FL | flsenate.gov bill pages + leg.state.fl.us citator PDFs | Weak (history PDFs ~3x/day) | same day / ~3x daily | same day, PDF | Yes, but Crawl-delay 10 | ~1 h+ | 2 |
| SC | scstatehouse.gov static bill pages + journals | No (only intro/current lists) | same day (unverified) | next day (journals); vote pages blocked | Partial (/votehistory, /query blocked) | ~1 h | 2 |
| NC | ncleg.gov RSS web services | Yes (ChamberActionsByDay date range) | same day | same day, HTML transcript | Yes, Crawl-delay 2 on www | 5 min | 5 |
