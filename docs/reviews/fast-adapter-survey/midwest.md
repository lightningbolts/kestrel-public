# Fast-adapter survey: Midwest and South-central (MN, IA, MO, AR, LA, WI, IL, MI, IN)

Surveyed 2026-11-26 (all legislatures out of regular session, so no live posting-speed test
was possible). Fetches used the UA `Kestrel/0.1 (+survey)`, about 3 to 6 pages per site.
"(unverified)" means from memory or a search snippet, not seen in a fetch today.

## MN Minnesota

1. **Sources.**
   - Revisor Bill Status API v1 (keyless XML): search `https://www.revisor.mn.gov/bills/status_result.php?...&format=xml`
     gives `STATUS_XML_URI` per bill; full record at `https://api.revisor.mn.gov/bills/v1/94/2025/0/HF/10/`
     (actions, text versions with `DATE_INSERT` timestamps, companion). Docs: `https://www.revisor.mn.gov/bills/service.php`.
   - No change list, no RSS for bill actions. Search form has action-type and committee filters but no date filter.
     House RSS (`house.leg.state.mn.us/rss/rss.asp`) is Session Daily news only.
   - Daily change proxy: House and Senate journals (Senate list `https://www.mnsenate.gov/journals/journal_list.php`, already used by our MN vote adapter).
   - Votes: already built (House `www.house.mn.gov/Votes/...`, Senate journals). Those sources carry votes, not bill actions.
2. **Posting speed.** Text versions carry timestamps (e.g. `DATE_INSERT 2025-02-06 11:26:33`); actions likely same day (unverified).
3. **robots.txt.** revisor.mn.gov: `User-agent: *` / `Disallow: /alpha/` `/beta/` `/search/doc_result.php`
   `/bills/status_results.php` `/rules/status/result`. The API uses `status_result.php` (singular) so it is
   not matched, but it is one letter off: confirm with the Revisor. api.revisor.mn.gov has no robots.txt (404, so all allowed).
   house.mn.gov: `Disallow: /Fiscal2/` only. No Crawl-delay.
4. **Cost.** No change list, so a full re-crawl: about 9,000 to 10,000 HF+SF per biennium (unverified) x 1 request = about 2.6 h.
   Narrowing with the daily journal: 1 to 2 journal requests + N bills; a 100-bill burst is about 2 min.
5. **Freshness.** 3 h by full re-crawl; same day by journal-driven polling.
6. **Ease: 3.** Clean keyless XML per bill, but no change feed.
7. **Calendar.** Biennial legislature, annual sessions; Jan/Feb to mid/late May; part-time.
8. **Notes.** Check the `status_result(s)` robots line with the Revisor help desk before relying on search XML.

## IA Iowa

1. **Sources.**
   - Change list: Session Daily, actions taken on a given day: `https://www.legis.iowa.gov/legislation/billTracking/sessiondaily` (date picker, GA selector; latest listed date 10/02/2026).
   - Daily Legislation (Bill Packet, bills and amendments filed per day): `/legislation/billTracking/billpacket`; Clip Sheets per day: `/legislation/billTracking/houseClipSheet`, `senateClipSheet`.
   - Per bill: `https://www.legis.iowa.gov/legislation/billTracking/billHistory?billName=HF%20100&ga=91` (HTML, links to journal pages); BillBook `/legislation/BillBook?ga=91&ba=HF100` for versions.
   - No RSS or bulk file for bills (the RSS on `/subscribe` is general); email "Bills & Rules Watch" needs an account.
   - Votes: in House and Senate Journal PDFs (`/docs/publications/HJNL/20250122_HJNL.pdf`); no separate roll call page found (unverified).
2. **Posting speed.** Session Daily is same day (unverified); journals next day. Page notes the journal is the official record.
3. **robots.txt.** `User-agent: *` / `Disallow: /chambers/`; Sitemap only. Paths above are allowed. No Crawl-delay.
4. **Cost.** 1 Session Daily request per poll + 1 per changed bill. Quiet poll 1 s; 100-bill burst about 100 s. About 3,000 bills, study bills and resolutions per GA (unverified).
5. **Freshness.** 15 min for actions; next day for votes (journal PDFs).
6. **Ease: 3.** HTML day list is a real change list; votes are PDF-only.
7. **Calendar.** Annual sessions in a two-year GA; mid-January to April/May (100-day per diem target in year 1, 100 days year 2); part-time. 92nd GA starts January 2027.
8. **Notes.** Plain server-rendered HTML, no bot wall seen.

## MO Missouri

1. **Sources.**
   - House XML exports (official, keyless): index `https://documents.house.mo.gov/`; bill list `https://documents.house.mo.gov/xml/261-BillList.xml` (2,101 House bills for 2026 R);
     per bill `https://documents.house.mo.gov/xml/261-HB2.xml` with actions (Guid, PubDate), RollCall with TotalYes/TotalNo/TotalPresent, journal pages, amendments, NextHouseHearing.
     Also `UpcomingHearingList.xml`, `CalendarList.xml`, `SenateActList.xml` (House actions on Senate bills). Regenerated hourly.
   - `LastTimeRun` in the bill list is NOT a change marker: every bill showed today 18:xx to 19:00, and per-bill Last-Modified moves each hour too.
   - Senate change list: Daily Actions `https://www.senate.mo.gov/BillTracking/Actions/DailyActions?selectedId=20260514&year=2026&session=R`,
     Action Range `/BillTracking/actions/actionrange?year=2026&session=R`, bill list `/BillTracking/Bills/BillList?year=2026&session=R`.
   - Votes: House totals in bill XML (whether member-level is in `RollCall` is unverified); Senate votes in journal PDFs `https://www.senate.mo.gov/26info/Journals/...pdf`.
2. **Posting speed.** House XML hourly (docs: "scripts run on the hour should pick up the latest version"). Senate daily actions same day (unverified).
3. **robots.txt.** house.mo.gov `User-agent: *`: `Disallow: /bill.aspx`, `/billcontent.aspx`, `/billcentral.aspx`, `/BillTracking/PDFViewer/`, `/*?`, `Crawl-delay: 120`, with a note to use documents.house.mo.gov instead.
   documents.house.mo.gov: `User-agent: *` / `Crawl-delay: 20`; the docs also say do not poll more than once every half hour.
   senate.mo.gov: `Disallow: /Trade/`, `/DistrictWebApps/` only, so the paths above are allowed.
4. **Cost.** House: no usable change list, and Crawl-delay 20, so a full refresh is 2,101 x 20 s = about 11.7 h. Senate: 1 daily-actions request + N bills at 1/s.
   Workable plan: the hourly bill list + CalendarList + UpcomingHearingList (3 req), then refetch only the House bills named on today's calendar, hearings, or Senate daily actions (about 50 to 150 x 20 s = 17 to 50 min).
5. **Freshness.** Senate side 15 min; House side 1 h at best for targeted bills, about 12 h for a full refresh.
6. **Ease: 3.** Documented XML, but no change marker and a 20 s crawl delay.
7. **Calendar.** Annual; early January to mid-May, plus a September veto session; part-time.
8. **Notes.** House states it may block scripts that cause load. House website itself is effectively off limits (`/*?` disallowed, 120 s delay).

## AR Arkansas

1. **Sources.**
   - Change list: Recent Bill Activity by date `https://arkleg.state.ar.us/Bills/RecentActivities?date=2026-11-25` (also `?refresh=true` "AutoRefresh"); Recently Filed `/Bills/RecentlyFiled`; `/Bills/ReturnedFromCommittee`.
   - Per bill: `https://arkleg.state.ar.us/Bills/Detail?id=HB1001&ddBienniumSession=2025%2F2025R` (actions and roll call links). This is the page our existing AR vote adapter reads, so it carries bill actions too.
   - Documents via `/Home/FTPDocument?path=...` (PDF). No RSS or bulk XML found.
   - Votes: already built (roll call pages linked from bill detail).
2. **Posting speed.** The page is titled by today's date and offers auto-refresh, which suggests same-hour posting (unverified in session; today shows "No bill actions found").
3. **robots.txt.** `User-agent: *` / `Allow: /` (blocks only ChatGPT agents). All paths allowed, no Crawl-delay.
4. **Cost.** 1 request per poll + 1 per changed bill (+ roll call pages). Quiet 1 s; 100-bill burst about 2 to 3 min. About 2,000 to 2,500 bills per regular session (unverified).
5. **Freshness.** 5 to 15 min.
6. **Ease: 4.** Real dated change list in HTML; the parser for bill detail already exists.
7. **Calendar.** Regular session in odd years (January to April); fiscal session in even years (April to May); part-time. 96th GA regular session 2027.
8. **Notes.** The site needs JavaScript for some features, but the activity and detail pages are server-rendered.

## LA Louisiana

1. **Sources.**
   - Change list: Daily Legislative Actions, one PDF per chamber per day, indexed at `https://www.legis.la.gov/legisdocs/26RS/LastLegs.htm` (Last-Modified Mon 1 Jun 2026 21:49 GMT, the last day of the session, so it is updated the same day).
   - Per bill: `https://www.legis.la.gov/legis/BillInfo.aspx?s=26RS&b=HB1` (history with date, chamber, journal page; document links). Bill lists: `BillSearchListQ.aspx?s=26RS&r=HB1*` (unverified pattern).
   - Votes: floor votes are PDFs (`ViewDocument.aspx?d=1477014`, "Senate Vote on HB 1 FINAL PASSAGE (#1381)"); committee votes HTML (`CommitteeVote.aspx?moi=1006444`).
   - No RSS, API, or bulk file found. "MyLegis" tracking needs an account.
2. **Posting speed.** Daily actions PDF same day (evening). Bill history and vote PDFs are probably same hour (unverified).
3. **robots.txt.** legis.la.gov and www.legis.la.gov return 404 for /robots.txt, so everything is allowed. No Crawl-delay.
4. **Cost.** Daily PDF is 2 requests (but only once a day). Intraday needs a re-crawl: about 2,000 to 2,500 instruments per regular session (unverified) x 1 = about 40 min; + vote PDFs per changed bill.
5. **Freshness.** 45 min by re-crawl in session; same evening by the daily PDF.
6. **Ease: 2.** ASP.NET WebForms HTML, PDF floor votes, PDF-only change list.
7. **Calendar.** Annual; 2026 RS ran March 9 to June 1; part-time. Even-year general and odd-year fiscal sessions alternate (unverified details); frequent extraordinary sessions (251ES, 241ES to 243ES listed).
8. **Notes.** Sorting history uses `__doPostBack`; the default view is fine.

## WI Wisconsin

1. **Sources.**
   - Per bill history (HTML): `https://docs.legis.wisconsin.gov/2025/proposals/ab1` (date, chamber, action, journal page, vote link).
   - Votes list per chamber: `https://docs.legis.wisconsin.gov/2025/related/votes/assembly` (av0001 ... av0292+, each linked to its bill); each roll call `/2025/related/votes/assembly/av0005` (HTML; PDF also in `/document/votes/2025/...`).
   - Journals `/document/journals/2025/top`, floor calendars `/document/calendar/2025/top`, committee schedule `http://committeeschedule.legis.wisconsin.gov`.
   - RSS feeds exist (`/feed/2025/proposals/reg/asm/bill/ab1`, `/feed/custom/allfloor`) but robots.txt disallows `/feed/`. Feeds would need written permission.
2. **Posting speed.** History entries are dated by day only. Journal-linked, so likely same day (unverified).
3. **robots.txt.** `User-agent: *` / `Disallow: /frame$` `/frame/` `/scroll/` `/feed/` `/doc/feed/` `/breadcrumbs/` `/preferences` `/search`. Proposal, votes and journal paths are allowed. No Crawl-delay.
4. **Cost.** No allowed change list. Vote lists (2 req) find new roll calls cheaply. Full bill re-crawl: about 2,500 to 3,000 proposals per biennium (unverified) x 1 = about 45 min.
5. **Freshness.** 45 min to 1 h for actions; 5 min for new floor roll calls via the vote list.
6. **Ease: 2.** Clean HTML but no allowed change feed. Asking LTSB to allow `/feed/` for our UA would make it a 4.
7. **Calendar.** Biennial; floor periods January to March/April of the second year, more in the first year; part-time with a long interim.
8. **Notes.** None seen (no bot wall).

## IL Illinois

1. **Sources.**
   - Bulk: `https://ftp.ilga.gov/` (HTTPS directory listing). Bill status XML per bill: `https://ftp.ilga.gov/Legislation/104/BillStatus/XML/10400HB5841.xml` (sponsors, synopsis, all actions with date and chamber). Also `/BillStatus/HTML/` and bill text folders.
   - The single listing `https://ftp.ilga.gov/Legislation/104/BillStatus/XML/` (1.5 MB, 13,198 files: HB 5,841, SB 4,245, HR 1,108, SR 1,000, AM 805, ...) shows a modified date per file, so it works as a change list.
   - Site says "synchronized from the ILGA production systems once each day during scheduled off-hours" (files stamped about 11:20 PM).
   - Votes: PDFs on www.ilga.gov per bill (unverified; the vote history URL I tried returned 500). Not in the bill status XML.
2. **Posting speed.** Bulk: next day (nightly). ilga.gov itself is probably same hour (unverified).
3. **robots.txt.** Same file on www.ilga.gov and ftp.ilga.gov: `User-agent: *` / `Disallow: /account` `/admin` `/search` `/api`; `Crawl-delay: 10`; comment: "Automated systems should prefer the file repository above instead of repeatedly crawling the interactive website."
4. **Cost.** 1 listing + N changed files at 10 s each. Quiet poll 10 s; 100 changed bills about 17 min; a busy night of 1,000 changes about 2.8 h. Crawling ilga.gov per bill (13,000 x 10 s) takes 36 h, so it is not workable.
5. **Freshness.** Daily (bulk). Votes: daily at best, through PDFs.
6. **Ease: 4** for actions (bulk XML + dated listing); 2 for votes.
7. **Calendar.** Biennial GA, annual sessions; January to May 31, plus fall veto session (October/November); near full-time with year-round session days.
8. **Notes.** The 10 s crawl delay means no intraday freshness; this is not faster than Open States by much except in cost.

## MI Michigan

1. **Sources.**
   - RSS change list: `https://legislature.mi.gov/documents/publications/RssFeeds/billupdate.xml` ("Changes to bill status every 5 minutes during legislative session"; 14 items in today's file; each item has the bill URL and Last Action). Also `comschedule.xml` (meetings).
   - Keyless SOAP API "LITWebServices": `https://legislature.mi.gov/litwebservices/litwebservices.asmx` with `GetHistoryActionsForBill`, `GetBillGeneralInfo`, `GetDocumentsForBill`, `GetAllSponsorsForBill`, `getMeetingsbyDateRangeChamberXML`, `getNewestJournalLink`, `GetNewestCalendarLinkXML`.
   - Per bill page: `https://legislature.mi.gov/Bills/Bill?ObjectName=2026-SB-1218`.
   - Votes: roll calls are recorded in the House and Senate Journals (bill history names roll call numbers); member-level votes only in journals (unverified).
   - Official policy page: `https://legislature.mi.gov/Home/AutomatedDataCollectionPolicy` (allows automation at max 1 request per second).
2. **Posting speed.** RSS rebuilt every 5 min in session (stated in the feed). Journals same or next day (unverified).
3. **robots.txt.** legislature.mi.gov/robots.txt returns 404, so all allowed. The policy page's 1 req/s limit is binding and matches ours; it warns of blocking under high load.
4. **Cost.** 1 RSS request per poll + about 2 SOAP calls per changed bill (history + documents). Quiet 1 s; 100-bill burst about 3.5 min. About 7,000 bills per two-year session (unverified).
5. **Freshness.** 5 min (poll the RSS every 2 to 5 min, since it holds only a short window of items). Votes: same or next day via journals.
6. **Ease: 5.** Official change feed + documented keyless API.
7. **Calendar.** Biennial session (2025-2026, 103rd Legislature); meets year-round; full-time.
8. **Notes.** Feed also fires on typo fixes, so diff by content hash (rule 4). Polling slower than the feed's window could miss items: keep a fallback daily sweep.

## IN Indiana

1. **Sources.**
   - Legislature-issued key API: `https://api.iga.in.gov` (`x-api-key` header). We hold `INDIANA_API_KEY` (decision 0076). Docs at `https://docs.api.iga.in.gov` are a JS app that answered 403 to our fetch, so endpoint details here are unverified.
   - From memory (unverified): `/{session}/bills`, `/{session}/bills/{name}`, `/{session}/bills/{name}/actions`, `/{session}/rollcalls`, `/{session}/meetings`, `/{session}/calendars`. Open States' IN scraper fetches bills and roll calls from it (decision 0076 notes roll calls come with bills).
     I could not confirm a recent-actions or `since`/date filter endpoint; treat change discovery as unconfirmed. Ask IGA, or read the docs with the key in a browser.
   - Public site `https://iga.in.gov` is a JS-only React app; roll call PDFs are linked from bills (unverified).
2. **Posting speed.** Unknown; likely same day (unverified).
3. **robots.txt.** `api.iga.in.gov/robots.txt` answers 403 "Invalid API key" without the key (decision 0076 reads it with the key). `iga.in.gov/robots.txt` returns the SPA HTML (no real robots file).
4. **Cost.** If no change list: about 1,400 bills in a long session, 900 in a short one (unverified) x about 3 requests (bill, actions, roll calls) = about 70 min long session. If a date-filtered actions list exists: 1 to 2 requests + N x 3.
5. **Freshness.** About 1 h (re-crawl); 5 to 15 min if a dated actions endpoint exists.
6. **Ease: 3.** JSON API with a free legislature key, but no confirmed change list and docs we could not read.
7. **Calendar.** Annual; long session in odd years (January to late April), short session in even years (January to mid-March); part-time.
8. **Notes.** Key required even for robots.txt and PDFs served through the API.

## Summary table

| Code | Best source | Change list? | Actions lag | Votes lag | robots OK? | Freshness | Ease |
| --- | --- | --- | --- | --- | --- | --- | --- |
| MN | api.revisor.mn.gov bill XML + journals | No (journal proxy) | same day (unverified) | built (House/Senate) | Yes (check `status_result.php`) | 3 h re-crawl / same day | 3 |
| IA | Session Daily + billHistory HTML | Yes (daily HTML) | same day (unverified) | next day (journal PDF) | Yes | 15 min | 3 |
| MO | Senate DailyActions + House XML exports | Senate yes; House no | Senate same day; House 1 h | House XML totals; Senate PDF | Yes, but House docs Crawl-delay 20 | 15 min Senate, 1 h targeted House | 3 |
| AR | /Bills/RecentActivities?date= + Bills/Detail | Yes (dated HTML) | same hour (unverified) | built | Yes | 5 to 15 min | 4 |
| LA | BillInfo.aspx + Daily Actions PDF | Daily PDF only | same day | same hour, PDF (unverified) | Yes (no robots) | 45 min | 2 |
| WI | docs.legis proposal pages + vote lists | No (feeds blocked by robots) | same day (unverified) | 5 min via vote list | Yes except /feed/ | 45 to 60 min | 2 |
| IL | ftp.ilga.gov BillStatus XML + dated listing | Yes (nightly) | next day | PDF on ilga.gov (unverified) | Yes, Crawl-delay 10 | daily | 4 (votes 2) |
| MI | billupdate.xml RSS + LITWebServices SOAP | Yes (RSS, 5 min) | 5 min | journals, same/next day | Yes (no robots; 1 req/s policy) | 5 min | 5 |
| IN | api.iga.in.gov (legislature key) | Unconfirmed | unknown | with bills (unverified) | With key only | 1 h (15 min if dated endpoint) | 3 |
