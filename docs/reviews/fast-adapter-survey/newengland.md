# Fast-adapter source survey: New England (CT, RI, MA, VT, NH, ME)

Fetched 2026-11-26, about 7:00-8:35 PM ET. All six legislatures are out of formal session today, so posting speed below comes from timestamps in the data, not from watching a live session.

## CT Connecticut

1. **Sources**
   - Bulk FTP, keyless: `ftp://ftp.cga.ct.gov/pub/data/`. It holds `bill_history.csv` (917 KB, 11,615 rows, 1,283 bills for 2026, columns `sess_year, bill_num, act_desc, act_date, qual1, qual2, sort_order`), `bill_info.csv` (titles, LCO number, calendar numbers, amendments), `introducer.csv`, `comm_ref.csv`, `committee.csv`, `subject.csv`, and `actions.csv` (the action-code table). Each file also comes as .txt and .zip.
   - Per-year FTP trees: `ftp://ftp.cga.ct.gov/2026/` with `vote/h/pdf/`, `vote/s/pdf/` (roll call PDFs), `bul/` (daily Bulletin HTM), `jnl`, `amd`, `lcoamd`, `fn`/`fna` (fiscal notes), `ba` (bill analyses), `tob` (bill text), `act`, `jfr`, `ts`.
   - Bill status pages `cga.ct.gov/asp/cgabillstatus/...` exist, but robots.txt disallows them (item 3).
   - No API and no RSS seen.
   - Roll calls are PDF only, one file per vote, named like `2026HV-00316-R00HB05426-HV.PDF`. A new-file listing of that directory works as a change list for votes.
2. **Posting speed**
   - The FTP files all carried an 8:00 PM ET stamp on 11/26. How often they refresh is unknown; I saw one refresh stamp, so it is at least daily (unverified whether hourly).
   - `act_date` is a date only (`2026-03-06 00:00:00`), so actions come with no time of day.
   - Votes post within hours. The last 2026 House roll call PDFs were written at 1:15 AM on May 7, the night of sine die.
3. **robots.txt** (`www.cga.ct.gov`): `User-agent: *` / `Disallow: /cgi-bin/` / `Disallow: /asp/cgabillstatus/` / `Disallow: /asp/menu/` / `Disallow: /html/` / `Disallow: /Misc/` (plus images, js, audio). There is no Crawl-delay. The FTP host has no robots file, which is normal for FTP. The bulk FTP paths are allowed, but the HTML bill status pages are not.
4. **Request cost**
   - A quiet poll is 1 FTP directory listing plus about 3 CSV pulls when the stamps change: 4 requests, about 4 s.
   - A burst of 100 changed bills costs the same 4 s, because the bulk files hold every bill. There are no per-bill requests.
   - Votes add 2 directory listings, plus 1 PDF per new vote.
5. **Achievable freshness:** as fresh as the FTP refresh cycle. That is daily for sure, and possibly hourly (unverified). Votes take about 1 h.
6. **Ease: 4.** These are clean bulk CSVs from the legislature, with a directory listing as the change signal. Points off because actions have no times, votes are PDF only, and the refresh cadence is not documented.
7. **Session calendar:** annual and part-time. Odd years run January to early June; even years run February to early May.
8. **Notes / blockers**
   - The FTP directory holds stray `.zip.tmp*` files, so read the `.csv` files, not the zips.
   - The `.zip` files (as opposed to `_csv.zip`) are stale, dated 11-11.
   - A new action shows up as a new row, so diff on (bill, act_desc, act_date, sort_order).

## RI Rhode Island

1. **Sources**
   - Bill status, history, daily introductions, and calendars are all on `status.rilegislature.gov` (for example `bill_history.aspx`, `daily_introductions.aspx`, `calendars.aspx`). robots.txt blocks that host (item 3).
   - Floor roll calls: `https://votes.rilegislature.gov/Votes/House` and `/Votes/Senate`. These are HTML lists by session day, years 2003-2026.
   - Bill text: `https://webserver.rilegislature.gov/BillText00/` through `BillText15/` (directories).
   - Journals: `www.rilegislature.gov/journals/...` (SharePoint pages linking to PDFs).
   - `www.rilegislature.gov` is SharePoint. The `_vti_bin/owssvr.dll?...XMLDATA=1` list exports appear on the home page, but they cover site lists, not bills.
   - No API, RSS, or bulk files for bill status found.
2. **Posting speed:** unknown for actions. The site disclaimer says the data gets "regular daily updates". Vote lag is unknown.
3. **robots.txt**
   - `status.rilegislature.gov`: `User-agent: *` / `Disallow: /`. Everything is blocked.
   - `www.rilegislature.gov` blocks only the testimony PDFs (`Disallow: /Special/comdoc/*.pdf`, `/senators/SenateComDocs/*.pdf`).
   - `votes.rilegislature.gov` and `webserver.rilegislature.gov` return 404 for robots.txt, which means allowed.
   - So votes, bill text, and journals are allowed, and bill actions are not.
4. **Request cost**
   - Votes: 1 list request per chamber, plus 1 per new session day.
   - There is no compliant per-bill action source. Actions would have to come from journal PDFs: 1-2 PDFs per session day.
   - About 2,500 bills per year (unverified).
5. **Achievable freshness:** about 1 h for floor votes. Actions are only available from journals, which takes days.
6. **Ease: 1.** The one bill status host is blocked entirely by robots.txt.
7. **Session calendar:** annual and part-time, January to June.
8. **Notes / blockers**
   - The Open States RI scraper reads `status.rilegislature.gov`, which this robots.txt disallows (unverified that it still does). Rule 12 may apply to our own scraper server too. Worth asking.
   - The votes pages print a "please enable scripts" banner, but the data is in the HTML.

## MA Massachusetts

1. **Sources**
   - Keyless public API with Swagger docs: `https://malegislature.gov/api/swagger/v1/swagger.json` (no `securityDefinitions`). Useful endpoints:
     - `/GeneralCourts/194/Documents`: all 12,129 documents in one 12.6 MB response that takes about 30 s. It has no updated-at field.
     - `/GeneralCourts/194/Documents/{n}/DocumentHistoryActions`: actions with timestamps, for example `2025-02-27T10:38:52.38`.
     - `/GeneralCourts/{gc}/Branches/{branch}/RollCalls` and `/RollCalls/{n}`, which the existing adapter already uses.
     - `/GeneralCourts/{gc}/Committees/CommitteeVotes`, `/Hearings`, `/GeneralCourts/{gc}/HouseJournals`, `/SenateJournals`, `/Documents/{n}/Amendments`.
   - No change-list or "since" endpoint exists. The closest signal is the journal list (the last House journal is 20261123) and `https://malegislature.gov/Bills/RecentBills` (HTML, newly filed bills only).
   - Yes: the roll-call API source does also carry bill actions, through `DocumentHistoryActions` on the same API.
2. **Posting speed:** history actions carry clock times, which suggests they are entered the same day (unverified). Journals post days later. Roll call lag is known from the existing adapter.
3. **robots.txt:** `User-agent: *` / `Disallow:` (empty), so everything is allowed. There is no Crawl-delay.
4. **Request cost**
   - With no change list, a full re-crawl is about 12,100 documents x 1 request, which is about 3.4 h at 1 req/s.
   - A practical alternative:
     - Re-read the whole Documents list once a day (1 request) to catch new bills.
     - Re-read the history of active bills (not yet reported or dead) on a tier, for example 1,500 active bills = 25 min.
     - Read hearings and journals at 1 request each per poll.
5. **Achievable freshness:** about 30-60 min for active bills on a tiered re-crawl, 3-4 h for every bill. Votes are as now.
6. **Ease: 3.** A documented keyless JSON API, but with no change feed, so every poll is a crawl.
7. **Session calendar:** biennial General Court, full-time. Formal sessions run January of the odd year to July 31 of the even year, then informal sessions to year end.
8. **Notes / blockers:** the Documents list response is huge and slow, so give it a long timeout.

## VT Vermont

1. **Sources**
   - Bill page `https://legislature.vermont.gov/bill/status/2026/H.1` (HTML). It shows only a "Last Recorded Action" line inline.
   - The full action history loads by AJAX from `bill/loadBillDetailedStatus/2026/{id}`, and roll calls from `bill/loadBillRollCalls/...`. robots.txt disallows both.
   - Lists: `/bill/introduced/2026`, `/bill/all-house/2026`, `/bill/all-senate/2026`, `/bill/released/2026`. These likely fill from the disallowed `loadBillsIntroduced` (unverified).
   - House and Senate journals and calendars (HTML/PDF): the existing vote adapter reads roll call summary pages plus journals for names.
   - Answer for the brief: the existing vote adapter's sources (roll call pages and journals) carry votes, not a bill action feed. Journals do record actions, but as prose.
2. **Posting speed:** unknown for actions. Journals post the next day or later (unverified).
3. **robots.txt:** `User-agent: *` / `Crawl-delay: 30` / `Disallow: /bill/loadBillDetailedStatus/` / `Disallow: /bill/loadBillRollCalls/` / `Disallow: /bill/loadBillRollCallDetails/` / `Disallow: /bill/loadBillsIntroduced/`. The structured action data is blocked, and every request must be 30 s apart.
4. **Request cost** at 30 s per request:
   - Re-crawling bill pages for "Last Recorded Action" across about 1,500 bills per biennium (unverified) takes about 12.5 h.
   - Journals take 2 requests per session day (about 1 min).
   - A burst of 100 bills is about 50 min.
5. **Achievable freshness:** daily, from journals. Last-action-only bill pages take about 12 h.
6. **Ease: 1.** robots.txt blocks every structured action and vote endpoint, and the crawl delay is 30 s.
7. **Session calendar:** biennial and part-time, with annual sessions from January to May (into June in some years).
8. **Notes / blockers:** Open States' VT scraper is believed to read `loadBillDetailedStatus` JSON, which is a disallowed path (unverified; the vote adapter docstring already notes OS reads a disallowed member path).

## NH New Hampshire

1. **Sources**
   - Dynamic data dump, keyless: `https://gc.nh.gov/dynamicdatadump/`. Pipe-delimited files:
     - `Docket.txt`: 3.2 MB, every action. Fields: session, LSR id, entry timestamp, bill, body, action text, timestamp. Example: `2026|2694|10/23/2026 3:13:23 PM|HB1710|H| Interim Study Report...`.
     - `RollCallSummary.txt` (69 KB) and `RollCallHistory.txt` (5 MB, member votes).
     - `LSRs.txt`, `LsrsOnly.txt`, `LsrSponsors.txt`, `Committees.txt`, `legislators.txt`, `BodyStatusCodes.txt`.
   - Table docs: `https://gc.nh.gov/downloads/ODBC%20and%20Data%20Table%20Structure.pdf`.
   - Bill status HTML at `/bill_Status/`, and roll calls at `/nhgcrollcalls/`.
   - Email subscriptions at `/subscribe/billManagement.aspx`.
2. **Posting speed**
   - Docket rows carry the time each action was entered, to the second, so actions are entered the same day.
   - Roll calls post the next day. Example: Senate roll calls of 8/19/2026 were entered at 8/20 9:43 AM.
   - The files regenerate on demand. After a dump-page load, `Last-Modified` jumped to that second (01:25:14Z, then 01:28:24Z).
3. **robots.txt** (`gc.nh.gov`; gencourt.state.nh.us redirects there): `User-agent: AhrefsBot` / `Disallow: /`, then `User-agent: *` / `Crawl-delay: 11`. Every path is allowed, with requests 11 s apart.
4. **Request cost**
   - A poll is the dump page, `Docket.txt`, and `RollCallSummary.txt`: 3 requests x 11 s, about 33 s.
   - Add `RollCallHistory.txt` only when the summary changes.
   - A burst of 100 bills costs the same, because the files are whole dumps with no per-bill requests.
   - About 1,000-1,500 bills per year (unverified).
5. **Achievable freshness:** 5 min for actions. Votes arrive within 5 min of entry, which is next day.
6. **Ease: 5.** Documented bulk dumps from the legislature, regenerated live, with action timestamps.
7. **Session calendar:** annual sessions within a biennial legislature, part-time, January to June.
8. **Notes / blockers**
   - The 11 s crawl delay is the only limit.
   - The Docket file is 3.2 MB per poll, so use `If-Modified-Since` / `ETag`. The server sends an `ETag`.

## ME Maine

1. **Sources**
   - The Bill Tracker SPA (`https://legislature.maine.gov/billtracker/`, Durandal and Breeze) calls a keyless Breeze/OData JSON backend. The backend is undocumented but public:
     - `https://legislature.maine.gov/backendLM/breeze/data/Stamp`. These are actions, with fields `StampID, LegislativeItemID, StampDate, Chamber, StampText`.
     - Metadata: `https://legislature.maine.gov/backendLM/breeze/data/Metadata`. Entities: LegislativeItem, Rollcall, RollcallDetail, Amendment, Sponsor, Version, Committee, Member, LegislativeSession.
   - A global change list works:
     - `Stamp?$filter=StampID gt {cursor}&$orderby=StampID`. StampID increases with each entry.
     - `Rollcall?$filter=RollcallID gt {cursor}&$expand=RollcallDetails`. This returns votes with Yeas, Nays, Excused, and NotVoting.
     - The second backend, `/backend/breeze/data/...`, carries Request, RequestAction, CommitteeVote, CommitteeReport, CommitteeTestimony, and Document.
   - The old LawMakerWeb is disallowed (item 3).
2. **Posting speed**
   - The latest Stamp was dated 2026-11-18T11:58:34, a "received by the Clerk" action during the interim.
   - StampDate carries a clock time, so clerks enter actions the same day (unverified during session).
   - `RollcallDateTime` is a date only.
3. **robots.txt:** `User-agent: *` / `Disallow: /bills/default_ps.asp` / `/bills/search_ps.asp` / `/LawMakerWeb` / `/legis/LawMakerWeb` (plus the `/legis/` copies). There is no Crawl-delay. `/billtracker/`, `/backendLM/`, and `/backend/` are allowed.
4. **Request cost**
   - A quiet poll is 2 requests (Stamp and Rollcall since the cursor), about 2 s.
   - A burst of 100 changed bills is still 2 requests for discovery, since the Stamp rows carry the action text, plus about 1 request per bill to refresh the item (`LegislativeItem` with `$expand=Sponsors,Rollcalls,Amendments`), about 100 s.
   - About 2,000-2,300 LDs per legislature (unverified).
5. **Achievable freshness:** 5 min.
6. **Ease: 4.** A real change list from a JSON OData backend, but undocumented, so its shape could change without notice.
7. **Session calendar:** biennial and part-time. The first regular session runs December or January to June of the odd year; the second runs January to April of the even year. The 133rd convenes in December 2026.
8. **Notes / blockers**
   - The OData query options in use are `$filter`, `$orderby`, `$top`, and `$inlinecount`.
   - StampDate can be out of order with StampID (backdated entries), so the cursor should be StampID.
   - The backend reports its internal host as `www.mainelegislature.org`.

## Summary table

| Code | Best source | Change list? | Actions lag | Votes lag | robots OK? | Freshness | Ease |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CT | FTP `ftp.cga.ct.gov/pub/data` CSVs, plus vote PDF directories | Partly (file stamps, directory listing) | Same day to daily (refresh cadence unverified) | Hours | Yes for FTP; status pages blocked | Daily, possibly hourly | 4 |
| RI | `votes.rilegislature.gov` for votes; actions only from journals | No | Daily (status host blocked) | Unknown | No: `status.` disallows `/` | Votes about 1 h; actions days | 1 |
| MA | `malegislature.gov/api` (keyless, Swagger) | No | Same day (unverified) | Known from existing adapter | Yes | 30-60 min (tiered), 3-4 h (full) | 3 |
| VT | Journals plus bill pages (last action only) | No | Next day or later | Next day (journals) | Structured endpoints blocked, 30 s delay | Daily | 1 |
| NH | `gc.nh.gov/dynamicdatadump` Docket and RollCall dumps | Yes (timestamped full dump) | Same day | Next day | Yes, 11 s delay | 5 min | 5 |
| ME | `legislature.maine.gov/backendLM/breeze/data` Stamp and Rollcall (OData) | Yes (StampID cursor) | Same day (unverified) | Same day to next (unverified) | Yes (LawMakerWeb blocked, backend allowed) | 5 min | 4 |
