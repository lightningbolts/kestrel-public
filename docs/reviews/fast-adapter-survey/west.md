# Fast-adapter source survey: West (CA, OR, NV, AZ, NM, CO, UT, ID, MT)

Surveyed 2026-11-26 with curl (UA `Kestrel/0.1 (+survey)`), one robots.txt per host and a few pages each.
"(unverified)" marks anything from memory or not seen in a fetch. None of these states is in regular session today.

## CA California

1. **Sources.**
   - Bulk: https://downloads.leginfo.legislature.ca.gov/ (directory listing, seen). Full dump `pubinfo_daily_<Day>.zip` (~1.1 GB) rebuilt every night around 21:23 PT. Incremental `pubinfo_<Day>.zip` (27 KB to 2.6 MB), stamped around 21:20 PT on days with changes. Session archives `pubinfo_2025.zip` (1.2 GB, 2026-11-22). Schema in `pubinfo_load.zip`.
   - Tables inside (unverified, from memory): bill_tbl, bill_version_tbl, bill_history_tbl, bill_detail_vote_tbl, bill_motion_tbl, committee_hearing_tbl, each with a `trans_update` timestamp. Roll calls with member names are in bill_detail_vote_tbl, so votes come from the same file.
   - Per-bill HTML: leginfo.legislature.ca.gov/faces/billNavClient.xhtml (unverified). No API, no RSS found.
2. **Posting speed.** Bulk: daily (nightly ~21:20 PT, seen in the file timestamps). The site itself is usually same-day (unverified).
3. **robots.txt.** leginfo.legislature.ca.gov returned a Cloudflare "Just a moment..." challenge (HTTP 403) even for `/robots.txt`, so the HTML site is effectively closed to a bot. downloads.leginfo.legislature.ca.gov: robots.txt 404 (no rules), so allowed.
4. **Cost.** 1 request per night for the incremental zip (plus the full dump weekly as a check). Session about 2,500 to 3,000 bills a year, ~5,500 per biennium (unverified). Quiet or burst: 1 request.
5. **Freshness.** Daily (bulk file, ~21:20 PT).
6. **Ease: 4.** Official, documented bulk file with daily incremental deltas and votes, but only nightly; the live site is behind Cloudflare.
7. **Calendar.** Biennial session (2025-26, 2027-28), meets every year about January to end of August; full-time.
8. **Notes.** Do not scrape leginfo (Cloudflare challenge). Incremental zips are named by weekday and overwritten weekly, so fetch every night or miss a day; the full daily dump repairs gaps. Large downloads (1.1 GB) should be rare.

## OR Oregon

1. **Sources.**
   - OData API, keyless: https://api.oregonlegislature.gov/odata/odataservice.svc/ (seen). Collections: LegislativeSessions, Measures, MeasureHistoryActions, MeasureVotes, CommitteeVotes, MeasureDocuments, MeasureAnalysisDocuments, CommitteeMeetings, CommitteeAgendaItems, CommitteeProposedAmendments, FloorSessionAgendaItems, CommitteePublicTestimonies, Legislators, and more. `$format=json`, `$filter`, `$orderby`, `$top` work (tested).
   - Every entity has `CreatedDate` and `ModifiedDate` (seen in `$metadata`), so `$filter=ModifiedDate gt datetime'...' or CreatedDate gt ...` is a change list.
   - Per-member roll calls: MeasureVotes rows (`Vote: "Aye"`, `VoteName`, `MeasureHistoryId`). Committee votes in CommitteeVotes.
   - Per-bill HTML fallback: olis.oregonlegislature.gov/liz/<session>/Measures/Overview/<bill> (unverified).
2. **Posting speed.** Same minute to same hour. Sample of 200 2026R1 history actions: CreatedDate minus ActionDate median 1.7 min, p10 0.15 min, p90 110 min. HB 4145 floor vote: action 14:54, vote rows created 16:19 (85 min).
3. **robots.txt.** api.oregonlegislature.gov and olis.oregonlegislature.gov both return 404 for /robots.txt: no rules, all paths allowed.
4. **Cost.** ~6 to 8 filtered requests per poll (actions, votes, committee votes, measures, documents, meetings, agenda items), no per-bill requests because rows come back in bulk. Quiet poll ~8 s; burst of 100 bills ~10 to 20 s (a few extra pages). 2025R1 had 3,466 measures (counted with `$count`).
5. **Freshness.** 5 min.
6. **Ease: 5.** Documented keyless OData with modified timestamps on every table, votes included.
7. **Calendar.** Annual: long session odd years (January to late June, 160 days), short session even years (February to March, 35 days); part-time. Next: 2027R1 in January 2027.
8. **Notes.** `ModifiedDate` is null on fresh rows (seen on MeasureVotes), so filter on both CreatedDate and ModifiedDate. Dates are Pacific local time with no offset. Best source in this region.

## NV Nevada

1. **Sources.**
   - NELIS HTML: https://www.leg.state.nv.us/App/NELIS/REL/83rd2025/Bills (lists by type, e.g. `?selectedBillTypes=AB`), per-bill `.../Bill/<id>/Overview`. Tabs (history, votes, text) load by AJAX from `.../Bill/FillSelectedBillTab` and `.../Bill/GetDetail` (seen in page source; parameters unverified). The 84th (2027) session is already live at `/App/NELIS/REL/84th2027/` with BDRs.
   - Other lists: `/Bills/Introduced`, `/Bills/Passed/BecameLaw`, `/Bdrs/List`, `/App/Calendar/A/` (seen as links).
   - No API, no RSS, no bulk file found. Alerts exist only in the paid "Personalized Legislative Tracking" (PLT) subscription, which we cannot use.
2. **Posting speed.** Unknown; NELIS is the clerks' live system, so likely same day (unverified).
3. **robots.txt.** `User-agent: *` ... `Disallow: /*.axd`, `Disallow: */Reports/*`, `Disallow: */reports/*`, `Disallow: */ExhibitDocument/*`, `Disallow: /App/Opinions/*`, two old FiscalNote paths. No Crawl-delay. Bill, history, and vote paths are allowed; NELIS "Reports" pages (which would be the closest thing to a daily report) are not.
4. **Cost.** No change list: full re-crawl. ~1,300 bills and resolutions a session (unverified) x ~3 requests (overview, history, votes) = ~3,900 s, about 65 min. If the list pages show the last action date (unverified), poll ~11 list pages (~11 s) and fetch only changed bills: burst of 100 = ~5 min.
5. **Freshness.** 1 h (full crawl), 15 min if list pages carry last-action dates.
6. **Ease: 2.** HTML scraping with AJAX tab endpoints, no change list, Reports disallowed.
7. **Calendar.** Biennial, odd years only, 120 days, early February to early June; part-time. Next: February 2027.
8. **Notes.** ASP.NET MVC site with AJAX partials; check whether the tab endpoints return HTML fragments that can be called directly.

## AZ Arizona

1. **Sources.**
   - Bill status app: https://apps.azleg.gov/BillStatus/BillOverview/<id> (seen in search results) and a calendar search. A JSON API under apps.azleg.gov/api/ is used by the app (unverified, from memory).
   - www.azleg.gov: agendas and caucus packets (PDF), `/xml/` feeds (disallowed). No documented API found.
2. **Posting speed.** Unknown.
3. **robots.txt.** apps.azleg.gov: `User-agent: *` / `Disallow: /` (everything blocked). www.azleg.gov: `User-agent: *` / `Crawl-delay: 120`, `Disallow: /DocumentsForBill.asp`, `/FormatDocument.asp`, `/xml/`, `/search/`, `/aspWebCalendar/`, and others. So bill status is blocked, and the rest of the main site allows one request every two minutes.
4. **Cost.** Not usable as is. At 120 s per request even 1,800 bills (unverified count per year) x 1 request would take 60 h.
5. **Freshness.** None without permission.
6. **Ease: 1.** robots.txt blocks the bill status host completely.
7. **Calendar.** Annual, January to about June (no fixed end); part-time.
8. **Notes.** Blocker. The only path is to ask the Arizona Legislature (Legislative Council / ITS) for written permission or a data feed. Open States scrapes apps.azleg.gov today (unverified).

## NM New Mexico

1. **Sources.**
   - IIS directory listings (seen): https://www.nmlegis.gov/Sessions/26%20Regular/ with `bills/`, `votes/`, `Floor_Amendments/`, `Committee_Subs_And_Amendments/`, `firs/` (fiscal impact reports), `Tabled_Reports/`, `final/`. Each listing shows a modified timestamp per file, which works as a change list for new versions and votes.
   - Roll calls: PDFs only, `votes/<BILL>SVOTE.PDF` / `HVOTE` (seen, e.g. `SM016SVOTE.PDF` 2/13/2026 3:40 PM).
   - Per-bill HTML: https://www.nmlegis.gov/Legislation/Legislation?chamber=H&legtype=B&legno=1&year=26 (unverified pattern); list at `/Legislation/Legislation_List` (200 OK).
   - No API, no RSS found.
2. **Posting speed.** Vote PDFs: same day (file timestamps cluster within minutes of floor sessions, e.g. 11:23 to 11:26 PM). Actions: unknown; the bill page uses coded actions by legislative day and often lags a day (unverified).
3. **robots.txt.** `User-agent: *` / `Disallow: /*.axd`. Everything we need is allowed. No Crawl-delay.
4. **Cost.** Poll ~5 directory listings (~5 s) to catch new votes and versions. Actions need a re-crawl of bill pages: ~1,200 bills in a 60-day session, ~800 in a 30-day session (unverified) x 1 request = 13 to 20 min. Burst of 100 changed files: ~100 s.
5. **Freshness.** 15 min for votes and versions; 30 min for actions (full crawl).
6. **Ease: 2.** Directory timestamps help, but votes are PDFs and actions need an HTML crawl with coded action strings.
7. **Calendar.** Annual: 60 days in odd years (January to March), 30 days in even years (January to February); part-time, unpaid.
8. **Notes.** Vote PDFs need a PDF parser and a fixture set. Map "Yes" to Aye.

## CO Colorado

1. **Sources.**
   - New Rails site https://leg.colorado.gov/. Per-bill page `/bills/hb26-1001` (seen) has bill history, committee votes (`/committee_meeting_hearing_items/<id>/votes/<id>`) and floor votes (`/bill_votes/<id>`, seen with Yes/No/Absent/Excused and a timestamp like 02/06/2026 01:33:06 PM).
   - Change list: bill search `/bills/bill-search` has a sort option "Last Action Descending" (seen) plus filters `sessions[]`, `chambers[]`, `measures[]`, `page`.
   - No API, no RSS found (searched). `.json` returns 406.
2. **Posting speed.** Unknown for actions; vote pages carry exact vote timestamps, which suggests they post from the clerk system the same day (unverified).
3. **robots.txt.** `User-agent: *` ... `Disallow: /bill_files/*/download`, `/bill_amendments/*/download`, `/committee_report_files/*/download`, `/house/calendar`, `/house/journal`, `/senate/calendar`, `/senate/journal`, `/summary_attachments/`, `Allow: /`. No Crawl-delay. Bill pages, bill search, and vote pages are allowed; bill text downloads, calendars and journals are not.
4. **Cost.** Poll 1 to 2 search pages sorted by last action (~2 s). Per changed bill: 1 bill page + ~1 to 4 vote pages = ~3 requests. Burst of 100 bills: ~5 min. ~700 bills a session (unverified); full re-crawl ~35 min.
5. **Freshness.** 15 min.
6. **Ease: 3.** HTML scraping, but a sortable last-action list works as a change list and votes are on HTML pages.
7. **Calendar.** Annual, 120 days, January to early May; part-time.
8. **Notes.** Send `Accept: text/html` (curl's default `*/*` got 406). Bill text PDFs are disallowed by robots, so versions can be listed but not fetched without asking.

## UT Utah

1. **Sources.**
   - JSON service https://glen.le.utah.gov/ documented at https://le.utah.gov/data/developer.htm (seen). Needs a developer token from the "Get my developer token" link on that page (legislature key; free, terms of use apply).
   - Change list: `bills/<session>/billlist/<token>` "provides the update time for each bill" (quote from the docs). Per bill: `bills/<session>/<HB0001>/<token>`. Also `filelist`, `passedlist`, `calendars`, `legcal` (meetings), `committees`, `legislators`. Back to 2016GS.
   - Docs say data "updates as changes occur" but ask that billlist and calendars be checked "no more than once an hour".
   - Votes: le.utah.gov `/DynaBill/svotes.jsp` (disallowed). Whether the bill JSON carries roll calls is unverified.
2. **Posting speed.** "Updates as changes occur" per the docs; floor actions likely within minutes (unverified).
3. **robots.txt.** glen.le.utah.gov: 404, no rules. le.utah.gov: `User-agent: *` / `Crawl-delay: 10`, `Disallow: /DynaBill/svotes.jsp`, `/av/floorArchive.jsp`, `/av/committeeArchive.jsp`, `/templates/`, `/includes/`. The JSON service is allowed; the HTML vote page is not.
4. **Cost.** 1 billlist request per poll (once an hour), plus 1 request per changed bill. Quiet: 1 s; burst of 100: ~100 s. ~950 bills per session (unverified).
5. **Freshness.** 1 h (the legislature's own request), 15 min only with their consent.
6. **Ease: 4.** Documented JSON with per-bill update times; needs a legislature key and the once-an-hour limit.
7. **Calendar.** Annual, 45 days, late January to early March; part-time.
8. **Notes.** Store the token as a production secret (decision 0045). Confirm votes are in the bill JSON before relying on it; svotes.jsp is blocked.

## ID Idaho

1. **Sources.**
   - One list page with every 2026 measure and its status: https://legislature.idaho.gov/sessioninfo/2026/legislation/ (3.5 MB, 724 H/S bill links, seen).
   - Per-bill page `/sessioninfo/2026/legislation/H0500` (seen): dated history with full roll calls in the text ("PASSED - 68-0-2 AYES -- names ... NAYS -- None Absent -- names").
   - Also an "Ongoing Weekly Bill Status (PDF)" and the daily journals. No API, no RSS for bills (WordPress `wp-json` exists but only for site pages).
2. **Posting speed.** Same day. The page says statuses update "when the offices of the Secretary of the Senate and the Chief Clerk of the House publish the un-official daily journals", which are "published at the end of each legislative day".
3. **robots.txt.** `User-agent: *` / `Disallow: /wp-admin/`, `Disallow: /committee-calendar/action~*/`, `Disallow: /*/action~*/`, and some others; several SEO bots blocked. No Crawl-delay. `/sessioninfo/` is allowed.
4. **Cost.** 1 request per poll (the list page, diffed for changed status lines), then 1 request per changed bill. Quiet: 1 s; burst of 100: ~100 s. ~900 measures a year including resolutions.
5. **Freshness.** End of each legislative day (poll every 15 min to catch it).
6. **Ease: 3.** Easy HTML with roll calls inline and one list page as a change list, but it only updates when the day's journal posts.
7. **Calendar.** Annual, early January to late March or April; part-time.
8. **Notes.** Roll calls are text with last names only (and district numbers to tell apart members with the same name, e.g. "Crane(12)"), so they need a member map.

## MT Montana

1. **Sources.**
   - JSON API behind the new LAWS site: https://api.legmt.gov/ (found in https://bills.legmt.gov/ JavaScript; undocumented, keyless). `GET /bills/v1/activeSessions/getActiveSession` returned `{"id":2,"sessionId":3}`. `POST /bills/v1/bills/search?limit=&offset=` with `{"sessionIds":[3]}` returned 2,156 bills and drafts for the 2027 session, each with `draft.billStatuses[]` (every action, with `timeStamp`, `billStatusCode`, `vote`).
   - Per bill: `/bills/v1/votes/findByBillId?billId=`, `/committees/v1/executiveActions/findByBillId`, `/committees/v1/standingCommitteeMeetingBillHearings/findByBillId`, `/docs/v1/documents/getBillVersions?`, `getBillAmendments`, `getBillFiscalNotes`.
   - Also `votes.legmt.gov` (vote display site, not checked).
2. **Posting speed.** Unknown for floor actions; status rows carry exact timestamps (e.g. drafting status at 2026-09-03T08:46:51), which suggests live posting (unverified).
3. **robots.txt.** api.legmt.gov: `User-agent: *` / `Crawl-delay: 10`. bills.legmt.gov: `User-agent: *` / `Disallow:` (all allowed). The API is allowed at one request every 10 s.
4. **Cost.** At 10 s per request: bulk search with limit 1,000 = 3 requests (~30 s) per poll returns every bill's full status list, which diffs into a change list. Per changed bill ~1 to 2 more requests (votes, hearings) = 10 to 20 s. Quiet poll 30 s; burst of 100 bills ~17 to 33 min. ~1,600 introduced bills plus drafts (unverified).
5. **Freshness.** 5 to 15 min for actions; votes lag behind in bursts (crawl delay).
6. **Ease: 4.** Rich JSON with action timestamps returned in bulk, but undocumented and slowed by Crawl-delay 10.
7. **Calendar.** Biennial, odd years only, 90 legislative days, early January to late April or May; part-time. Next: January 2027 (drafts already live).
8. **Notes.** bills.legmt.gov HTML is wrapped in F5 bot-defense JavaScript (APM), so use the API, not the HTML. The API is undocumented: ask the Legislative Services Division to confirm bot use is OK. The JS also references bearbeta.legmt.gov (a beta host); use api.legmt.gov.

## Summary table

| Code | Best source | Change list? | Actions lag | Votes lag | robots OK? | Freshness | Ease |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CA | downloads.leginfo pubinfo daily zip | Yes (nightly incremental zip) | Next night (~21:20 PT) | Next night | Downloads host yes; leginfo behind Cloudflare | Daily | 4 |
| OR | api.oregonlegislature.gov OData | Yes (Created/ModifiedDate filter) | Median 1.7 min | ~1.5 h (one sample) | Yes (no robots) | 5 min | 5 |
| NV | NELIS HTML/AJAX tabs | No (Reports disallowed) | Same day (unverified) | Unknown | Yes, except */Reports/* | 1 h | 2 |
| AZ | apps.azleg.gov (blocked) | n/a | Unknown | Unknown | No (apps Disallow: /, www Crawl-delay 120) | None without permission | 1 |
| NM | nmlegis.gov dir listings + bill pages | Partial (file timestamps for votes/versions) | Likely next day (unverified) | Same day (PDF) | Yes | 15 to 30 min | 2 |
| CO | leg.colorado.gov HTML | Yes (search sorted by last action) | Unknown | Same day (unverified) | Yes; text downloads, calendars, journals disallowed | 15 min | 3 |
| UT | glen.le.utah.gov JSON (legislature key) | Yes (billlist update times) | Minutes (unverified) | Unverified in JSON; svotes.jsp disallowed | Yes for glen; le.utah.gov Crawl-delay 10 | 1 h (their limit) | 4 |
| ID | legislature.idaho.gov list page + bill pages | Yes (diff one list page) | End of legislative day | End of legislative day | Yes | Daily, end of day | 3 |
| MT | api.legmt.gov JSON (undocumented) | Yes (bulk search with status timestamps) | Unknown, likely minutes | Unknown | Yes, Crawl-delay 10 | 5 to 15 min | 4 |
