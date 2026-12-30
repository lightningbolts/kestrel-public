# Audit of decision 0149 for 16 smaller jurisdictions: can they beat 15 minutes?

- Date: 2026-11-26, 6:00 to 6:35 PM PT (Thanksgiving; no legislature in session).
- Method: curl with the User-Agent `Kestrel/0.1 (survey)`, plus web search and web fetch. I fetched each robots.txt once and 2 to 6 pages per host. I waited at least 1.2 s between requests to one host (3.2 s on NE, 10 s or more on UT, 11.5 s or more on NH). Nothing was crawled, and nothing in the repo changed. Raw responses were kept outside the repo.
- "(unverified)" marks anything I did not see in a response myself.
- "Posting lag" means how long the legislature takes to publish an action. "Our bound" means what 1 request per second, or the site's Crawl-delay, allows.

## Summary

| Code | Survey | New estimate | Best source | 5 min reachable? | What bounds it |
| --- | --- | --- | --- | --- | --- |
| SD | 15 min | **5 min** (1 to 2 min possible) | `sdlegislature.gov/api/Bills/BillStatus/{SessionId}`: every bill and every action in one response | **Yes** | The source's posting lag (unverified) |
| SC | about 1 h | **5 to 10 min** | `scstatehouse.gov/statusact.php` (POST): bills acted on within a date range, with full histories | **Yes** | The source's posting lag (unverified) |
| ND | 5 to 20 min | **5 min** if the JSON is regenerated during session (unverified); otherwise 5 to 20 min | `ndlegis.gov/api/assembly/{asm}/data/bills.json` and `roll_call.json`: documented, keyless | Probably | The JSON regeneration cadence (unverified) |
| PR | daily for actions | **5 to 15 min** to see a posted event | SUTRA `/medidas?fecha_evento_desde=…&fecha_evento_hasta=…`: an event-date filter | Yes for polling | Posting lag (events carry dates only; same day to days) |
| NH votes | next day | **Counts within 5 min**; Senate member votes next day; House member votes unknown | `Docket.txt`: roll call totals entered within minutes | Yes for counts | Senate member-level entry happens the next morning (source) |
| DE | 5 to 15 min | **5 min** (confirmed) | 8 RSS feeds; `/json/DailyRecords/*` endpoints now seen in the page source | Yes | The source (unverified until January) |
| IA | 15 min, votes next day | **5 min** for actions (unverified lag); votes still next day | Session Daily fragment `?action=getSessionDailyBills&layout=false` (1 request) | Yes for actions | Posting lag (unverified); votes come only from journal PDFs |
| LA | 45 min | **5 to 15 min if the daily PDF is rewritten during the day (unverified)**, else 45 min | Daily Legislative Actions PDFs `lastlegs/h{MMDD}.pdf` and `s{MMDD}.pdf` with a conditional GET | Maybe | Whether the PDF is rewritten during the day |
| UT | 1 h | **1 h for all bills; about 5 min for a watch set of 30 or fewer bills** | Keyless per-bill JSON `le.utah.gov/data/{session}/{bill}.json` (millisecond action times, vote counts) | Only for a subset | Our rate limit: `Crawl-delay: 10`, plus the legislature's 1 h limit on `billlist` |
| HI | 15 min | **5 to 10 min** (request count allows it; the pages are heavy) | `data.capitol.hawaii.gov` status reports | Yes, at about 12 MB a poll | Bandwidth and politeness, not a rule |
| NE | 15 min | **5 to 15 min** | Agenda-driven `view_bill.php` at `Crawl-delay: 3` | Borderline | Our rate limit (3 s Crawl-delay); `search_by_date.php` is disallowed |
| NM | 15 to 30 min | **15 min for votes and versions; actions 15 to 30 min** (possibly 5 min, unverified) | Directory listings; `Legislation_List` has an Actions column (unverified for the current session) | Votes and versions only | Posting lag for actions (coded, about a day, unverified) and crawl cost |
| KY | 15 min | **End of each legislative day** (source-bound), unless pages update during the day (unverified) | `apps.legislature.ky.gov/record/26rs/` | **No** | The source: the Record is "compiled ... after each legislative day" |
| NV | 1 h | **1 h** (confirmed); about 22 min with 1 request per bill | NELIS `Bill/FillSelectedBillTab` | No | Our rate limit (no change list; Reports disallowed) |
| CT | hourly or daily | **Hourly, on the hour (confirmed)**: average about 30 min, worst about 65 min | `ftp.cga.ct.gov/pub/data/*.csv` | No | The source's hourly regeneration |
| WV | not checked | **Still not checked**: every wvlegislature.gov host refuses or times out | `www.`, `bills.` and `blog.wvlegislature.gov` are all down | Unknown | Host outage |

Push candidates (inbound email). Each needs an account the owner must approve, and none of their speeds is verified:
- KY Bill Watch (kentucky.gov, "unlimited tracking")
- CT CGA Bill Tracking (email and text on a status change)
- DE Notification Service (introduced, passed, and the daily action sheet)
- UT `le.utah.gov/tracking/`
- NV PLT (free for 10 bills; a daily status email, so too slow)
- NE BillTracker (free for 15 bills, scans daily, so too slow)
- LA MyLegis (no bill emails; committee notices only)

---

## SD South Dakota — 15 min → 5 min

**Refuted.** The survey says there is no change list and a poll costs 666 requests. The SPA bundle (`/js/chunk-10b1f980.2d435154.js`, read in full) calls **`GET /api/Bills/BillStatus/{SessionId}`**.
- `BillStatus/71` returned all 666 bills in one response: 3,663,631 bytes in 1.85 s.
- It holds every action (5,599 `ActionLogs`). 1,649 of them carry an embedded `Vote` {VoteId, Yeas, Nays, Excused, Absent}.
- The response header is `cache-control: public,max-age=60`. There is no ETag or Last-Modified, so each poll downloads the full 3.7 MB.

Other endpoints the bundle calls (seen in the JS, not fetched):
- `/api/Bills/Session/Light/{id}`
- `/api/Bills/RSS/{BillId}`: a per-bill RSS feed
- `/api/Documents/LiveMeeting/{DocumentId}`: behind the route `/Session/Committee/LiveBoard/:DocumentId`, which looks like a live committee board (unverified)
- `/api/SessionCommittees/RSS/`
- `/api/BillLogs/*`

- **robots.txt:** `User-agent: *` disallows only browser logos, `/Unsupported.js` and `/pdfviewer`. `/api/` is allowed.
- **Cost at 1 req/s:**
  - A poll is 1 request (3.7 MB).
  - Each new roll call costs 1 more (`/api/Votes/{VoteId}`) to get member names.
  - Polling every 1 to 2 min would be polite. The server caches for 60 s.
- **Freshness:** **5 min**, and 1 to 2 min is possible.
- **Caveat:** `ActionDate` is the meeting's start time (most values are 14:00, 10:00, 13:00 or 07:45), not the time the action was posted, so the posting lag is unverified.
- **5 min reachable:** yes. Only the source's posting lag bounds it.

## SC South Carolina — about 1 h → 5 to 10 min

**Refuted.** The survey found no date-based change list. **`/statusact.php` ("Legislation Search by Status Activity") is one.** The page says it "produces a report of bills ... that may have been acted upon during a given period of time".
- It takes a POST with these fields: `op=statusactivitysearch`, `action=search`, `session=126`, `datetype=0`, `begindate=MM/DD/YYYY`, `end_date=MM/DD/YYYY`, `statustype=H|S|HC|SC` (House legislation, Senate legislation, House chamber, Senate chamber), and `summary=T`.
- A test for the Senate chamber on 05/07/2026 returned "48 bills found" in 655 KB.
- Each bill comes with its **full dated action history**, including roll call totals ("Roll call Ayes-24 Nays-19") and journal pages.
- **robots.txt:** `User-Agent:*` with `Disallow:/images/ /jpeg/ /gif/ /dashboard/ /sys/ /query /votehistory /pdfvotehistory.php`. `/statusact.php` is allowed.
  - `/dashboard/house.php` and `/dashboard/senate.php` are linked from the home page. They are probably the live floor boards, but **they are disallowed, so I did not fetch them.** Asking LSA for permission could give us live floor data.
  - The site now 301-redirects many `.php` URLs to extensionless ones (`/email.php` → `/email`). `statusact.php` still answers directly.
- **Cost:**
  - A poll is 2 POSTs (House chamber and Senate chamber, for today), each up to about 0.7 MB on a busy day: about 2 s.
  - No per-bill requests are needed for actions.
  - Member-level votes stay unavailable: `votehistory` is disallowed. Totals are in the action text.
- **Freshness:** 5 to 10 min. Actions carry dates only, and the posting lag during session is unverified.
- **5 min reachable:** yes, as far as our side is concerned. Watch Cloudflare and the response sizes.
- "Track Legislation" (`/listtracking/main`) offers email subscriptions with a free, validated account (web search; unverified latency).

## ND North Dakota — 5 to 20 min → 5 min (if regenerated during session)

**Refuted on the source.** The survey found no API. The live floor calendar page links to **`https://ndlegis.gov/legislative-api-documentation`**, which documents a **keyless static JSON API** ("No authorization key is required").
- Endpoints:
  - `/api/data/assemblies.json`
  - `/api/assembly/{69-2025}/data/sessions.json`
  - `members.json`
  - `committees.json`
  - `bills.json` (every bill with its sponsors, actions with date-time, versions and hearings)
  - `roll_call.json` (per-member Yea, Nay or Absent, from the 2023-24 biennium onward)
- HEAD checks:
  - `bills.json`: 7,821,719 bytes, `last-modified: Tue, 24 Nov 2026 17:48:23 GMT`
  - `roll_call.json`: 10,677,097 bytes, `last-modified: Mon, 14 Sep 2026`
  - `assemblies.json` has `last_updated` "2026-08-13T15:43:46".
- The docs do not say how often the files regenerate. **The cadence during session is unverified**, and it decides everything.
- Live floor page: `/legend/chamber_calendar/view/?chamber=H|S&legislative_day=` and `/legend/chamber_calendar/roll_call/view/` (the LEGEND chamber calendar). In session it may show floor actions and roll calls live (unverified).
- **robots.txt:** Drupal default. It disallows `/core/`, `/profiles/`, `/admin/`, `/search/`, `/user/*` and similar. `/api/` and `/legend/` are allowed, and there is no Crawl-delay.
- **Cost:** a poll is 2 conditional GETs (If-Modified-Since). The full download is about 18 MB, but only when a file changes.
- **Freshness:** 5 min if the files regenerate at least every few minutes. Otherwise use the survey's calendar-driven per-bill pages (5 to 20 min), or the LEGEND calendar page.
- **5 min reachable:** probably. It is bounded by how often the source regenerates the files.

## PR Puerto Rico — daily for actions → 5 to 15 min

**Refuted.** The survey says actions need a re-crawl of 6,000 to 8,000 measures. SUTRA's `/medidas` search form has the parameters **`fecha_evento_desde` and `fecha_evento_hasta`** (event date from and to), along with `fecha_radicacion_*`, `per_page` and others.
- `GET /medidas?fecha_evento_desde=2026-11-17&fecha_evento_hasta=2026-11-20` returned a filtered list: 34 pages at 5 per page, about 170 measures, against 1,216 pages unfiltered. That makes it an event-date change list.
- `per_page` accepts 5, 10, 20 or 50 in the UI.
- **robots.txt:** `User-Agent: *` / `Allow: /` / `Disallow: /SutraFiles/* /SutraFilesGen/* /admin /login`. GPTBot and ChatGPT-User are blocked. `/medidas` is allowed.
- **Cost:**
  - A poll is 1 to 2 requests (today's events, 50 per page, about 300 KB each).
  - Then 1 request per changed measure (`/medidas/{id}`).
  - A quiet poll takes about 2 s.
- **Freshness:** 5 to 15 min after OSL posts an event. Events carry dates only, and posting takes same day to days (unknown). Roll calls are still absent from SUTRA.
- **5 min reachable:** yes on our side. The source's posting lag bounds it.

## NH New Hampshire votes — next day → counts within 5 min

**Partly refuted.** `Docket.txt` (3,246,954 bytes, fetched once) records **roll call totals in the action text, entered within minutes of the vote**. Field 3 is the entry time:
- Senate, `8/19/2026 3:25:02 PM` HB1369: "Notwithstanding the Governor's Veto ... RC 24Y-0N, Veto Overridden".
- House, `8/19/2026 11:52:35 AM` HB1369: "Veto Overridden 08/19/2026: RC 305-12".
- Earlier House rows show the same pattern ("MA RC 206-147 02/06/2025", entered 2/6/2025 2:21 PM).

`RollCallSummary.txt` (69 KB, fetched once):
- Senate: all 90 of 2026's rows carry an entry stamp. The vote time is set to midnight. The entry lag from that midnight date is a median of 17.0 h (minimum 10.7 h, maximum 35.3 h). **Senate member-level votes arrive the next morning.**
- House: 329 rows carry exact vote times (for example `1/7/2026 11:12:09 AM`) but **no entry stamp**. When House member votes reach the dump is unknown, possibly the same day (unverified).

- **robots.txt:** `User-agent: AhrefsBot` / `Disallow: /`, then `User-agent: *` / `Crawl-delay: 11`. Unchanged.
- **Cost:** the same as the survey: 3 files at 11 s, about 33 s. Use ETag. Fetch `RollCallHistory.txt` only when the summary changes.
- **New freshness:**
  - Vote totals and outcomes: 5 min (from the Docket).
  - House member votes: unknown.
  - Senate member votes: next day.
- **5 min reachable:** yes for totals. For Senate names, the source's entry lag bounds it.

## DE Delaware — 5 to 15 min → 5 min (confirmed)

**Confirmed.**
- `/Daily` 301-redirects to `/DailyRecords`, which lists `/DailyRecords/Detail?date=YYYYMMDD`. A Detail page is about 450 KB.
- The JSON endpoints the survey marked unverified are now seen in page source: `/json/DailyRecords/GetCommitteeAssignmentWorkflow?committeeId=…&reportDate=…`, `/json/DailyRecords/GetDailyCommitteeReports?…` and `/json/CommitteeDetail/GetCommitteeReportDetail`.
- The 8 RSS feeds remain the change signal. They are empty until the 154th GA starts in January 2027.
- `/Resources/DE_NotificationService`: the state's email service carries notices for legislation "introduced or has passed the House or Senate", for the governor signing, and for "the daily agenda and daily legislative action sheet". It needs an account, and its latency is unverified.
- **robots.txt:** none. `/robots.txt` redirects to `/Error/PageNotFound` (HTTP 200 HTML), so everything is allowed.
- **Cost:** 8 RSS requests (8 s), or 1 to 2 DailyRecords JSON calls, then 2 to 3 per changed bill.
- **5 min reachable:** yes. The source's lag is unverified until there is session data.

## IA Iowa — 15 min (votes next day) → 5 min for actions; votes still next day

**Actions improved; votes confirmed.**
- The Session Daily page loads its table from an **HTML fragment endpoint** (seen in the inline JS): `/legislation/billTracking/sessiondaily?action=getSessionDailyBills&v.template=legislation/sessionDailyTable&layout=false&date=MM/DD/YYYY&ga=91&dailyAction=1,2,…,9`.
- For 05/15/2026 it returned 29,704 bytes, grouped by action class: voted out of the Senate or House, voted out of committee, passed on file, withdrawn, sent to the governor, vetoed, signed.
- It is keyed on the date the action was **"Filed on this date"**, so posting lag is the open question (unverified).
- Leaving out `dailyAction` returns an empty fragment, so pass the codes.
- No roll call page exists outside journal PDFs, and `/chambers/` is disallowed.
- **robots.txt:** `User-agent: *` / `Disallow: /chambers/`, with a sitemap. The fragment path is allowed.
- **Cost:** 1 request (about 30 KB) per poll, then 1 per changed bill (`billHistory`).
- **Freshness:** 5 min for actions, if Session Daily fills in during the day (unverified). Votes come the next day from journal PDFs (source-bound).
- **5 min reachable:** yes for actions on our side. Votes are bounded by the source.

## LA Louisiana — 45 min → 5 to 15 min if the daily PDF updates during the day (unverified)

**Possible improvement.**
- `LastLegs.htm` links one PDF per chamber per day, for example `https://legis.la.gov/LegisDocs/26RS/lastlegs/h0601.pdf`.
- HEAD checks:
  - `h0601.pdf` (sine die, June 1): `last-modified: Mon, 01 Jun 2026 21:39:43 GMT` (4:39 PM CDT), 63 KB. The index itself was modified 21:49:59 GMT.
  - `h0512.pdf`: `Tue, 12 May 2026 22:48:31 GMT` (5:48 PM CDT).
- Those are late-afternoon stamps on session days. That suggests the PDF is written during or right at the end of the floor day, not the next morning. Whether it is **rewritten** several times a day is unverified.
- If it is, polling 2 PDFs with If-Modified-Since every 5 min is a real change list. A changed bill then costs 1 BillInfo page plus vote PDFs.
- MyLegis tracks up to 100 instruments, but its email covers committee meeting notices only (web search). There is no bill push.
- **robots.txt:** 404 on both `legis.la.gov` and `www.legis.la.gov` (no rules).
- **Cost:** 2 conditional GETs per poll. Otherwise use the survey's re-crawl of about 2,300 bills.
- **5 min reachable:** only if the PDF is rewritten during the day. Otherwise the re-crawl at our rate limit bounds it at 45 min.

## UT Utah — 1 h → 1 h for all bills, about 5 min for a watch set

**Partly refuted.**
- The bill page script `/js/rexBill.js?r=8` loads **keyless static JSON**: `https://le.utah.gov/data/{sessionID}/{billNumber}.json` (for example `/data/2026GS/HB0001.json`).
- It returns `last-modified` and `etag` headers.
- `actionHistoryList` carries **millisecond action timestamps** ("2026-01-28 11:31:08.713", "House/ passed 3rd reading") and **roll call counts** (`voteID`, `voiceVote`, `voteStr` "71-0-4").
- So the survey's "votes not confirmed in the JSON" is refuted for counts. Member names stay in `svotes.jsp`, which is disallowed.
- **robots.txt (le.utah.gov):** `User-agent: *` / `Crawl-delay: 10`, with `Disallow: /templates/ /includes/ /DynaBill/svotes.jsp /av/floorArchive.jsp /av/committeeArchive.jsp /av/redirect.jsp` and some `/lfa/` dev paths. `/data/` is allowed.
  - The header comment reads "Curated on pubngx ... (2026-11-23). Expensive scrape hot-paths stay out of the sitemap; nginx rate limits remain."
  - `glen.le.utah.gov` was not re-checked; the survey saw a 404 there.
- `billlist.jsp?session=2026GS` (261 KB) shows each bill's numbering time, not its last action, so it is no change list.
- `www.utleg.gov` (named in the CSP headers, likely a new site) returned **403 to our UA on robots.txt**. I did not retry.
- **Cost at Crawl-delay 10:** about 950 bills × 10 s = 2.6 h for a full pass. So:
  - use the glen `billlist` once an hour (the legislature's limit) as the full change list
  - poll a watch set of 30 or fewer bills at 10 s each, about 5 min a cycle. The set is today's floor calendars and the bills customers watch.
- `le.utah.gov/tracking/` (bill tracking) needs a login. Whether it sends email or text, and how fast, is unverified.
- **5 min reachable:** only for a subset. Our rate limit (Crawl-delay 10) and the legislature's 1 h `billlist` limit bound the rest.

## HI Hawaii — 15 min → 5 to 10 min

**Confirmed source, faster cadence possible.**
- `data.capitol.hawaii.gov` robots.txt allows `/` and disallows only `*.axd`. Its first group (bingbot and others, plus `*`) is empty, which is harmless.
- The RSS page says feeds exist "for measure status, member page updates, and committee page updates". On a measure page the RSS icon is an ASP.NET postback button (`ctl00$MainContent$ImageButtonRSS`), not a link, so there is no site-wide feed.
- Measure tracking (`/account/measuretracking.aspx`) and hearing notification need a login. Their latency is unverified.
- A maintenance notice says that on 11/30/2026 the 2026 session content moves to Archives. Record fixtures before then.
- **Cost:** the survey's 4 status-report pages (about 12 MB). Try `active=true` to shrink them (unverified size). That is 4 requests a poll, so 5 min is fine on request count.
- **5 min reachable:** yes on request count. Bandwidth and the same-day, date-only status lines limit its value. The source posts dates, not times.

## NE Nebraska — 15 min → 5 to 15 min (bound by our rate limit)

**Confirmed.**
- **robots.txt:** `User-agent: *` / `Disallow: /trans/search.php /bills/search_by_date.php /bills/search_by_introducer.php` / `Crawl-delay: 3`. The home page links `search_by_date.php?SessionDay=2026`, but it stays off-limits.
- No RSS was found (web search). BillTracker (nebraska.gov) is free for 15 bills and "scans legislative information daily". The paid Premium tier is not allowed, so there is no fast push.
- **Cost:** agenda plus dayview (2 × 3 s), then the bills on today's agenda (30 to 80 × 3 s = 1.5 to 4 min).
- **5 min reachable:** borderline. Our Crawl-delay bounds it. Asking the Clerk for permission to use `search_by_date.php` would make it easy.

## NM New Mexico — 15 to 30 min → 15 min for votes and versions; actions possibly 5 min (unverified)

**Partly confirmed.**
- **robots.txt:** `User-agent: Googlebot` disallows `/signalr/` and `/*.axd`; `AhrefsBot` gets `Crawl-Delay: 2`; `User-agent: *` disallows only `/*.axd`.
- The `/Sessions/26 Regular/` listing shows folder times: votes 2/24/2026 3:30 PM, Floor_Amendments 2/18 10:10 PM, firs 6/22. It still works as a change list for votes and versions.
- `/Legislation/Legislation_List` has an **Actions column** with 100 to 2,000 results per page. The session is picked by WebForms postback; my GET with `?Session=26` showed 2005 data. One or two postbacks might return every current bill's coded action string, which would replace the 1,200-bill crawl (unverified).
- `/Downloads` is a web view of the same session folders ("Downloads- FTP").
- **Cost:** 5 listings per poll (5 s), plus about 2 list postbacks if that works.
- **5 min reachable:** yes for detecting votes and versions. Actions are bounded by the posting lag (coded actions often lag a day, unverified).

## KY Kentucky — 15 min → end of each legislative day (source-bound)

**Refuted in the other direction.** A University of Louisville library guide quotes the Legislative Record as "compiled ... after each legislative day for daily publication" (web search; I did not see LRC's own text).
- Pages carry a site-wide "Last updated: 11/16/2026 9:31 AM (EST)".
- Actions are dates only (`04/15/26: recommitted to Appropriations & Revenue (H)`).
- There is no Last-Modified or ETag on `hb109.html`, and the `/record/26rs/` directory index returns 403.
- Whether pages update during the day is unverified.
- **robots.txt:** `legislature.ky.gov` disallows `/_Layouts/ /SiteAssets/ /Lists/ /_catalogs/ /WorkflowTasks/`. `apps.legislature.ky.gov/robots.txt` returns 404 per the survey; I did not re-fetch it.
- **Push candidate:** **KY Bill Watch** (`kentucky.gov/services/pages/billwatch.aspx`), run by Kentucky.gov with LRC. It allows "unlimited tracking" and emails "when bills are added or change" (web search). An inbound-email adapter subscribed to every bill could act as a push source.
  - It needs a Kentucky.gov account, so the owner must approve.
  - Its latency is unverified. It is likely fed by the same daily compile.
- **5 min reachable:** no. The source compiles once a day; polling every 15 min only catches that compile sooner.

## NV Nevada — 1 h → 1 h (confirmed); about 22 min with 1 request per bill

**Confirmed.**
- **robots.txt:** unchanged (`*/Reports/*`, `/*.axd`, `*/ExhibitDocument/*`, `/App/Opinions/*`).
- The list fragment `HomeBill/BillsTab?selectedBillTypes=AB` (43 KB, 50 of 623 rows) shows number and title only, with no last action.
- The bill page shell (`/Bill/11742/Overview`, 65 KB) loads its tabs through `/Bill/FillSelectedBillTab` and `/Bill/GetDetail`. The shell carries tab counts ("Votes 2", "Amendments 0", "Meetings 4"), which could serve as cheap change hints.
- `/Histories` lists daily history PDFs (`/Session/83rd2025/History/...`). Out of session it shows only the finals; the in-session cadence is unverified, probably daily.
- PLT tracking is free for 10 items, with "immediate notifications of hearings" and a **daily** status notification (web search), so it is too slow.
- **Cost:** about 1,300 bills × 1 request = about 22 min a pass, if one tab call per bill is enough (unverified). Otherwise × 3 = 65 min.
- **5 min reachable:** no. There is no change list, so our rate limit bounds it.

## CT Connecticut — hourly or daily → hourly (confirmed)

**Confirmed hourly.**
- The survey saw an 8:00 PM stamp. My listing at 02:16 UTC (9:16 PM ET) showed `bill_history.csv`, `bill_info.csv`, `actions.csv` and the other files all at **`11-26-26 09:00PM`**. The files regenerate on the hour, even on a holiday.
- `act_date` is still a date only.
- **robots.txt:** `www.cga.ct.gov` disallows `/asp/cgabillstatus/`, `/cgi-bin/`, `/asp/menu/`, `/html/` and `/Misc/`. The FTP host has no robots file.
- **Push candidate:** CGA Bill Tracking (`/aspx/cgabilltracking/pub/CGABillTrack_Register.aspx`). It is free, by email or text, "whenever the bill's status changes" (web search; unverified latency and per-account limit). `/aspx/` is not disallowed, so it is allowed. It needs an account the owner approves.
- **Cost:** 1 listing plus about 3 CSVs per change.
- **New freshness:** an average of about 30 min, worst about 65 min. Votes come from the vote PDF directory listing, which survey data puts at about 1 h.
- **5 min reachable:** no by polling, because the source regenerates hourly. Only the email push could beat it (unverified).

## WV West Virginia — not checked → still not checked

**Still down.**
- From this Mac at 6:04 PM PT and again around 6:30 PM PT:
  - `www.wvlegislature.gov` (129.71.164.30) timed out on 443 and 80.
  - `home.`, `bills.` and `blog.wvlegislature.gov` (129.71.164.52) timed out.
  - WebFetch got `ECONNREFUSED` on both IPs.
- Web search shows a newer portal, **`bills.wvlegislature.gov/bills/2026/RS/{h|s|a}`**, with status codes and dates per bill (for example "SIGN GOV | 03-14-2026"). `Bills_all_bills.cfm` has a "Last Action" column (unverified; snippets only). No official API or feed turned up.
- **robots.txt:** could not be fetched.
- **Estimate:** 15 min if reachable, from diffing the list (the survey's figure). Not verified.
- Re-check when the hosts come back. The outage covers the whole 129.71.164.x range, so it is not a block aimed at us.

## Robots and request log (one line per host)

| Host | robots.txt fetched | Pages fetched |
| --- | --- | --- |
| `www.wvlegislature.gov`, `bills.wvlegislature.gov` | No (timeout) | 0 |
| `legislature.ky.gov` | Yes | 0 |
| `apps.legislature.ky.gov` | No (survey: 404) | 3 |
| `www.legis.iowa.gov` | Yes | 3 |
| `le.utah.gov` | Yes | 4, at 10 s or more apart |
| `www.utleg.gov` | 403 | 1 |
| `www.scstatehouse.gov` | Yes | 8, including redirects |
| `www.legis.la.gov` and `legis.la.gov` | Yes (404) | 5, including 2 HEAD |
| `www.leg.state.nv.us` | Yes | 4 |
| `sdlegislature.gov` | Yes | 4, including 2 JS bundles |
| `legis.delaware.gov` | Yes (no rules) | 4 |
| `ndlegis.gov` | Yes | 5, including 2 HEAD; plus 1 WebFetch of the API docs |
| `data.capitol.hawaii.gov` | Yes | 2 |
| `www.nmlegis.gov` | Yes | 4 |
| `nebraskalegislature.gov` | Yes | 1, at 3.2 s |
| `ftp.cga.ct.gov` | n/a | 1 listing |
| `sutra.oslpr.org` | Yes | 3 |
| `gc.nh.gov` | Yes | 3, at 11.5 s or more apart |
