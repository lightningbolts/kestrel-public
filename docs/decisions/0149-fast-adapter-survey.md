# 0149 Fast adapters for every legislature: source survey and build order

- Date: 2026-11-26
- Task: K-104
- Amended by: decision 0151 (a second read of every source)

## Context

Washington is the only state with a fast adapter (decisions 0003 and 0020). It polls a change list every 2 minutes and fetches only the bills that changed. Every other state comes from the Open States scrapers (decisions 0014 and 0043). They re-crawl the whole state on every run, so the best they can do is about 6 hours. Oregon's live scrape takes about 21 minutes on a typical run and up to an hour out of session. Congress has the govinfo BILLSTATUS watcher (30 minutes after a GPO batch) and the House and Senate roll call runner (60 minutes) (K-07, decision 0015). Vote-only adapters exist for AR, MA, MN, NJ and VT (decisions 0094 to 0098).

The owner asked for fast adapters for every legislature, plus DC, Puerto Rico and Congress, as close to real time as the free sources allow. This decision records step 1 of that request: the survey, and a ranked build order. Nothing here is built yet. Step 2 starts only after the owner approves the order.

### How the survey was done

Seven survey passes ran on 2026-11-26, one per region and one for Congress. Each pass fetched each host's `robots.txt` once and a few pages per host, by curl and web fetch, with a `Kestrel/0.1` survey User-Agent. Nothing was crawled, and nothing was stored in R2 or the database. The Congress pass made 5 Congress.gov API calls and 1 govinfo API call with the public `DEMO_KEY` to see what those APIs return. No key was created or stored.

It was Thanksgiving, and no legislature was in regular session. Posting lag is therefore measured from timestamps in the data where they exist (OR, NH, PA, the House Clerk, the Senate LIS). Elsewhere it is an estimate. Anything not seen in a fetch is marked "unverified" in the per-region notes. Each adapter task below re-checks its own source with live data before it builds, and records its fixtures then.

The detailed notes for each jurisdiction are in `docs/reviews/fast-adapter-survey/`. They give every URL, the `robots.txt` lines, the request costs, and the open questions. The tables below summarize them.

## Survey results

How to read the tables:
- **Freshness** is what an adapter can reach in session at 1 request per second (or the site's `Crawl-delay`, when that is longer).
- **Cost** is requests per quiet poll, and then requests per changed bill.
- **Ease** runs from 5 (a documented API or bulk file with a change feed) to 1 (blocked, or PDFs with no change list).

### Congress

| Source | Adds over K-07 | Lag at source | robots.txt | Cost per poll | Freshness | Ease |
| --- | --- | --- | --- | --- | --- | --- |
| House Clerk floor XML, `clerk.house.gov/floor/<YYYYMMDD>.xml` and `/Home/Feed` RSS | Live House floor actions by bill, with BILLSTATUS action codes (`act-id`). Each action names its roll call. | Median 0.2 min from the floor time to the last edit, over 5,546 actions. A vote result lands 5 to 25 min after the vote closes. | No robots.txt (404) | 1, plus 1 per new roll call | 2 to 5 min | 5 |
| House roll calls driven by the floor XML (the existing `evs/<year>/rollNNN.xml` fetch) | Fetches roll N as soon as the floor file names it, instead of a blind probe every 15 min | Minutes (the file has no timestamp) | No robots.txt | 0 extra | 5 to 10 min | 5 |
| Senate vote menu with a 5-minute conditional GET (the existing source) | Cuts our share of the lag from up to 15 min to 5 min | 20 to 50 min after the vote closes; a late-night vote posts the next morning | No rules (302 to a 404 page) | 1, plus 1 per new vote | 30 to 60 min (bound by the source) | 5 |
| docs.house.gov Bills This Week (Atom feed and the week XML) | The floor schedule and the version the House will consider, days ahead | Several updates a week | No robots.txt | 1, plus 1 per changed week | 15 min | 5 |
| docs.house.gov committee meetings (one RSS feed per committee, about 22, and the meeting XML) | House hearings and markups with bill numbers and status changes | Days ahead | No robots.txt | About 22, plus 1 per changed meeting | 30 min | 5 |
| Senate `general/committee_schedules/hearings.xml` | Senate hearings and business meetings with update times. Bills are named only in the `matter` text. | Days ahead | No rules | 1 | 30 min | 5 |
| govinfo `rss/bills.xml` | New bill text versions (pairs with decision 0046) | Daily, about 1 AM ET; introduced text 3 to 6 days late | Allowed | 1, plus 1 per version | Daily | 5 |
| Senate Daily Press Gallery (`dailypress.senate.gov`, WordPress `wp-json`) | The only near-live Senate floor signal found. It is free text from a Senate press office, not the official record. | Minutes | Allowed | 1 to 2 | 5 min, as a hint | 2 |
| Congress.gov API (`api.congress.gov/v3`, `fromDateTime`, `sort=updateDate`) | A change list up to one GPO batch (about 4 h) ahead of BILLSTATUS. It is not floor speed: the Library of Congress says actions usually update the morning after a session. | Hours | Needs a key; `www.congress.gov` robots.txt blocks AI agents by name, and a `Kestrel/` agent falls under the `*` rules | 1, plus 1 to 2 per changed bill | 5 to 15 min after Congress.gov | 4 |

There is no official, structured, live source for Senate floor actions. The LIS daily floor activity files stop at 2025-12-30. Senate floor actions therefore stay on BILLSTATUS, which takes 6 to 24 hours (H.R. 4464 passed at 9:43 AM on Nov 19 and first appeared in a batch 5.8 hours later).

**The owner's call: does the Congress.gov API key count under decision 0045?** This survey does not decide it.
- **For counting it:**
  - The Library of Congress is a legislative-branch agency.
  - The key is free to anyone, with no review.
  - The Library's own documentation links to the signup.
  - GPO's govinfo API uses the same kind of key.
- **Against counting it:**
  - The key is issued and held by api.data.gov, a shared key service that GSA (an executive-branch agency) runs on data.gov. One key works across many agencies.
  - The Library of Congress is a support agency, not the legislature. The chambers' own data (Clerk XML, Senate LIS XML) is published with no key.
  - The four keys decision 0045 allowed were each issued by the legislature's own office.
  - Spec section 1 lists calling the Congress.gov API on every run among the StatePulse mistakes.
  - Everything the API carries is also in keyless BILLSTATUS, about 4 hours later.
- **If the owner says yes:** a later task can add it as a change-list hint for the BILLSTATUS watcher. Nothing in the build order depends on it.

**An open question for the House floor adapter.** The Clerk's floor text differs from the BILLSTATUS text for the same action (BILLSTATUS adds words such as "(2/3 required)", and the Library of Congress adds its own row). The rule 8 `action_hash` will therefore not match across the two sources, and every House floor action would alert twice. K-106 must settle this in its own decision before it ships. The choices are to deduplicate on date, action code and chamber, or to store the floor actions as a separate source that BILLSTATUS supersedes.

### States, DC and Puerto Rico

| Code | Best official source | Change list | Actions lag | Votes | robots.txt | Cost per poll, then per bill | Freshness | Ease |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AK | BASIS REST API, `akleg.gov/publicservice/basis` (query in headers) | Yes, actions `startdate` | Same day | In the API | Allowed | 1, then 1 to 2 | 5 min | 5 |
| AL | ALISON GraphQL (keyless, undocumented) | Yes, `instrumentHistories` by date | Same day | `rollCallVotes`, named | No robots.txt | 1 to 2, then 1 per roll call | 5 min | 4 |
| AR | `arkleg.state.ar.us/Bills/RecentActivities?date=` and the bill detail page the vote adapter already reads | Yes, a dated page | Same hour (unverified) | Built (0094) | Allowed | 1, then 1 | 5 to 15 min | 4 |
| AZ | `apps.azleg.gov` bill status | — | Unknown | Unknown | **Blocked**: `apps.` has `Disallow: /`; `www.` sets `Crawl-delay: 120` | — | None without permission | 1 |
| CA | `downloads.leginfo.legislature.ca.gov` pubinfo nightly incremental zip (votes included) | Yes, nightly | Next night, about 9:20 PM PT | In the zip | Downloads host allowed; `leginfo` shows a Cloudflare challenge even on robots.txt | 1 a night | Daily | 4 |
| CO | `leg.colorado.gov` bill search sorted by last action, bill and vote pages | Yes, the sorted search | Unknown | HTML, named | Allowed, except text downloads, calendars and journals | 1 to 2, then about 3 | 15 min | 3 |
| CT | `ftp.cga.ct.gov/pub/data` CSVs; roll call PDF folders | Partly, file stamps | Daily, maybe hourly (unverified) | PDF only | FTP allowed; HTML bill status disallowed | About 4, no per-bill requests | Daily, maybe hourly | 4 |
| DC | LIMS API (Council key) | Unknown | Unknown | Unknown | **Blocked**: `lims.dccouncil.gov` has `Disallow: /` for every agent | — | None without permission | 1 |
| DE | `legis.delaware.gov/RSSFeeds/*` (8 feeds by stage) and Daily Activity JSON | Yes, RSS | Minutes | HTML | No robots.txt | 8, then 2 to 3 | 5 to 15 min | 3 |
| FL | `flsenate.gov` bill pages and the Online Sunshine citator PDFs | Weak: history PDFs about 3 times a day | Same day | PDF | Allowed; Senate `Crawl-delay: 10` | 2 PDFs, then 1 at 10 s | About 1 h | 2 |
| GA | `legis.ga.gov/api` JSON (token derived from a constant in the site's public JS, decision 0045) | Votes yes (`Vote/list`); bills by a 22-page status sweep | Near real time | In the API, named | No robots.txt | About 25, then 1 | 5 to 10 min | 4 |
| HI | `data.capitol.hawaii.gov` status reports (one page per measure type) and measure pages | A diff of the report | Same day | Inline text, named | `www.` blocks us at Cloudflare (403); `data.` allows all | About 4 pages (12 MB), then 1 | 15 min | 3 |
| IA | Session Daily (`legis.iowa.gov/legislation/billTracking/sessiondaily`) and bill history | Yes, by day | Same day | Journal PDF, next day | Allowed | 1, then 1 | 15 min (votes next day) | 3 |
| ID | One list page with every measure's status; bill pages with roll calls inline | Yes, a diff of one page | End of the legislative day | Inline text | Allowed | 1, then 1 | Daily | 3 |
| IL | `ftp.ilga.gov` BillStatus XML; one dated listing | Yes, nightly | Next day | PDF (unverified) | Allowed; `Crawl-delay: 10` | 1, then 1 at 10 s | Daily | 4 (votes 2) |
| IN | `api.iga.in.gov` (legislature key, `INDIANA_API_KEY`) | Not confirmed | Unknown | With bills | Key needed even for robots.txt | Unknown | 1 h, or 15 min if a dated endpoint exists | 3 |
| KS | `kslegislature.gov/li/api/v13/rev-1/bill_status/` (whole session, 8 MB) and per-measure Atom feeds | Yes, the full dump has `revno` and timestamps to the second | Timestamped | HTML | No robots.txt | 1, then 1 to 2 per vote | 5 min | 5 |
| KY | `apps.legislature.ky.gov/record/<session>/` proceedings and committee vote pages | Yes, daily pages | Same day | One PDF per bill | Allowed | 4, then 1 to 2 | 15 min | 3 |
| LA | `legis.la.gov` BillInfo pages; a Daily Actions PDF per chamber | A daily PDF only | Same day | PDF | No robots.txt | Re-crawl of about 2,300 bills | 45 min | 2 |
| MA | `malegislature.gov/api` (keyless, Swagger), `DocumentHistoryActions` | No | Same day | Built (0095) | Allowed | Tiered re-crawl, about 1,500 active bills | 30 to 60 min | 3 |
| MD | `mgaleg.maryland.gov/<YYYY>RS/misc/billsmasterlist/legislation.json` (8 MB) | Yes, `StatusCurrentAsOf` per bill | Under 1 h | PDF | No robots.txt | 1, then 1 to 4 | 15 min to 1 h | 4 |
| ME | `legislature.maine.gov/backendLM/breeze/data` `Stamp` and `Rollcall` (OData, undocumented) | Yes, `StampID` and `RollcallID` cursors | Same day | In the API | Backend allowed; LawMakerWeb disallowed | 2, then 1 | 5 min | 4 |
| MI | `legislature.mi.gov` `billupdate.xml` RSS (rebuilt every 5 min in session) and the keyless LITWebServices SOAP | Yes | 5 min | Journals | No robots.txt; the site's policy allows 1 request per second | 1, then 2 | 5 min | 5 |
| MN | `api.revisor.mn.gov` bill XML, driven by the daily journals | No; the journals act as a proxy | Same day | Built (0097) | Allowed (confirm one `status_result.php` line) | 1 to 2, then 1 | Same day, or 3 h by full re-crawl | 3 |
| MO | Senate Daily Actions; House XML exports at `documents.house.mo.gov` | Senate yes; House no | Senate same day; House hourly | House totals; Senate journal PDF | House docs `Crawl-delay: 20`; `house.mo.gov` 120 | Senate 1, then 1; House only the bills on the day's calendar | 15 min Senate; 1 h House | 3 |
| MS | `billstatus.ls.state.ms.us/<year>/pdf/all_measures/allmsrs.xml` and per-bill history XML | Yes, one bulk last-action file | Same day, stamped to the minute | PDF | No robots.txt | 1 (conditional GET), then 1 to 2 | 5 min | 5 |
| MT | `api.legmt.gov` JSON (undocumented) | Yes, bulk search with status timestamps | Likely minutes | In the API | Allowed; `Crawl-delay: 10` | 3 at 10 s, then 1 to 2 | 5 to 15 min | 4 |
| NC | `ncleg.gov` RSS web services, `ChamberActionsByDay/<year>/<H|S>/<from>/<to>/RSS` | Yes, an action date range | Same day | HTML transcripts | Allowed; `www` `Crawl-delay: 2` | 2, then 1 to 2 | 5 min | 5 |
| ND | `ndlegis.gov` static bill-action pages, driven by the day's calendar | No | Same day | Inline, named, with times | Allowed | Calendar, then 50 to 100 bills | 5 to 20 min | 3 |
| NE | `nebraskalegislature.gov` bill and vote pages, driven by the daily agenda | No; `search_by_date.php` is disallowed | Unknown | HTML, named | Allowed; `Crawl-delay: 3` | Agenda, then 30 to 80 bills at 3 s | 15 min | 2 |
| NH | `gc.nh.gov/dynamicdatadump` `Docket.txt`, `RollCallSummary.txt`, `RollCallHistory.txt` | Yes, full dumps with entry timestamps | Same day | Entered the next day | Allowed; `Crawl-delay: 11` | 3 at 11 s, no per-bill requests | 5 min (votes next day) | 5 |
| NJ | `pub.njleg.state.nj.us/leg-databases/<year>data/DB<year>.zip` (175 MB); the existing vote zips | Yes, by zip `Last-Modified` | Hours | Built (0096) | Allowed | 1 HEAD, then 1 large GET | 1 h | 4 |
| NM | `nmlegis.gov` directory listings (file timestamps) and bill pages | Partly, for votes and versions | Likely next day | PDF | Allowed | 5 listings; actions need a re-crawl of about 1,200 bills | 15 min for votes and versions; 30 min for actions | 2 |
| NV | NELIS HTML and its AJAX tabs | No; the `*/Reports/*` pages are disallowed | Same day (unverified) | Unknown | Allowed, except Reports | Full re-crawl, about 3,900 requests | 1 h | 2 |
| NY | Senate Open Legislation API `/api/3/bills/updates` (legislature key, `NEW_YORK_API_KEY`); Assembly site for Assembly votes | Yes, timestamped | Minutes (unverified) | Senate in the API; Assembly in HTML | Allowed | 1 per 1,000 updates, then 1 to 2 | 5 min | 5 |
| OH | SOLAR API `search-prod.lis.state.oh.us/api/v2/` (keyless) | Partly: a legislation list by `revno`, but no action list | Same day, timestamped | In the actions, named | Allowed | 1, then a rotation of `/actions/` | 5 min for new bills and versions; 30 to 45 min for actions | 4 |
| OK | `oklegislature.gov` | — | Unknown | PDF | **Blocked**: `Disallow: /` for every agent except Google, Bing and DuckDuckGo | — | None without permission | 1 |
| OR | `api.oregonlegislature.gov/odata` (keyless) | Yes, `CreatedDate` and `ModifiedDate` on every table | Median 1.7 min | In the API, named; about 1.5 h (one sample) | No robots.txt | 6 to 8 filtered requests, no per-bill requests | 5 min | 5 |
| PA | `palegis.us/data` Bill History XML (hourly on weekdays) and the per-chamber votes RSS | Yes | 1 h | RSS within minutes | Allowed; avoid legacy `legis.state.pa.us` (`Crawl-delay: 5`) | 2 to 4, plus 1 zip an hour, then 1 per roll call | 5 min for votes; 1 h for actions | 5 |
| PR | SUTRA `sutra.oslpr.org/medidas/{id}` | No; new measures by sequential id only | Same day to days | None in SUTRA | Allowed, except the `/SutraFiles/` PDFs | 1 to 5 probes; actions need a re-crawl | 15 min for new measures; daily for actions | 2 |
| RI | `votes.rilegislature.gov` for votes; actions only in journals | No | Days | HTML | **Bill status blocked**: `status.rilegislature.gov` has `Disallow: /`; the votes host is allowed | — | About 1 h for votes; days for actions | 1 |
| SC | `scstatehouse.gov` static bill pages and journals | No | Same day | Journals the next day; `votehistory` pages disallowed | Partly allowed | Rotation of about 3,500 pages | About 1 h | 2 |
| SD | `sdlegislature.gov/api` JSON (keyless) | No | Same day, timestamped | `/api/Votes`, named | Allowed | 1 per bill (about 666) | 15 min | 4 |
| TN | `wapp.capitol.tn.gov` | — | Unknown | Unknown | **Blocked**: `Disallow: /` for every agent not named | — | None without permission | 1 |
| TX | `ftp.legis.state.tx.us/bills/<session>/billhistory/` XML, with `history_periodic.xml` (about hourly) and `history.xml` (daily) | Yes | About 1 h | House and Senate journals, next day | FTP allowed, and TLC asks data firms to use it | 1 to 2, then 1 | 1 h (votes next day) | 4 |
| UT | `glen.le.utah.gov` JSON (free developer token from the legislature) | Yes, `billlist` update times | Minutes (unverified) | Not confirmed in the JSON; `svotes.jsp` disallowed | Allowed | 1 an hour (the legislature's own limit), then 1 | 1 h | 4 |
| VA | LIS CSVs at `lis.blob.core.windows.net/lisfiles/<session>/` (hourly in session) and the LIS partner API (legislature key, `VIRGINIA_API_KEY`) | Partly: HEAD or ETag on the CSVs | 1 h by CSV | `VOTE.CSV` hourly | Allowed | About 4 HEADs, then 2 GETs | 1 h, or about 15 min with the API | 4 |
| VT | Journals; bill pages show only the last action | No | Next day | Built (0098) | Structured endpoints disallowed; `Crawl-delay: 30` | 2 a session day | Daily | 1 |
| WA | WSLWS SOAP `GetLegislativeStatusChangesByDateRange` (built, decisions 0003 and 0020) | Yes | Minutes | In the service | Exception in decision 0003 | 3, then 6 | 5 min | 5 |
| WI | `docs.legis.wisconsin.gov` bill pages and per-chamber vote lists | No: `/feed/` is disallowed | Same day | HTML; new roll calls found in 5 min | Allowed, except `/feed/` | 2 vote lists, plus a re-crawl of about 2,800 bills | 45 to 60 min (votes 5 min) | 2 |
| WV | `wvlegislature.gov` Bill_Status pages | No | Unknown | PDF (unverified) | **Not checked**: both hosts timed out during the survey | About 2, then 1 to 2 | 15 min if reachable | 2 |
| WY | `api.wyoleg.gov` OData (keyless, undocumented) | Yes, `lastActionDate` filter | Same hour, stamped to the second | In the API, named | No robots.txt | 1, then 1 | 5 min | 5 |

## Decision

### 1. Shared rules for every fast adapter

These apply to every task from K-105 to K-150.

1. **Layout.**
   - Each adapter is `kestrel_ingest.adapters.<code>_<host>` with a `live` module, like `wa_wslws`.
   - It runs as `python -m kestrel_ingest.adapters.<code>_<host>.live` from cron under `flock -n`, through `infra/worker/run.sh`.
   - Its cursor is its own `ingest.cursors` row.
2. **Requests.**
   - All fetches go through `PoliteClient`. It honors robots.txt and a longer `Crawl-delay`, and it sends the rule 13 User-Agent.
   - An FTP source (TX, CT) gets the same pacing and User-Agent rules in a small FTP fetcher in `kestrel_ingest/http.py` (K-105).
   - A poll prefers a conditional GET (`ETag` or `If-Modified-Since`) wherever the host supports it.
3. **Raw first.** Every list, feed, dump and bill payload goes to R2 with an `ingest.raw_objects` row before it is parsed (rule 3).
4. **First run.**
   - With no cursor, the run is a backfill: no events and no deliveries (rule 5).
   - It saves progress so a stopped run resumes.
   - The first live run after it alerts only on real differences.
5. **Source precedence.**
   - The fast adapter becomes the primary source for its state in `pipeline/precedence.py` (decision 0014).
   - Open States keeps running as the backstop and fills only the fields the fast adapter lacks.
   - A vote-only adapter (AR, MA, MN, NJ, VT) keeps its role. The new adapter adds bill actions beside it, or extends it in the same package.
6. **Freshness.**
   - Each adapter adds its `ingest.freshness_targets` row by migration and in `schema.sql`, with `in_session_only = true`, at the freshness its task names.
   - It also adds a line to the spec section 5 table.
   - In session, the adapter polls at every cron start. Out of session, it runs once a day, as the WA runner does (decision 0020).
7. **Tests.** Fixtures are recorded once from the real source. The tests cover:
   - parser snapshots;
   - idempotency (the same payload twice writes no new events);
   - change detection (a before and after fixture pair writes exactly the expected events);
   - backfill silence;
   - vote sums, where the adapter writes votes.

   For a state not in session when the task runs, the fixtures come from the last session's data, and the task notes that its live check waits for January.
8. **Cron.**
   - The adapter's line goes into `infra/cron/crontab` in the same pull request.
   - It is not deployed to Kestrel-1 or to the archbox stand-in (`kc-*` timers) until the owner says so.
9. **Undocumented APIs.** The AL, GA, ME, MT and WY APIs are the legislature's own, behind its own website, but undocumented. They count as official sources under decision 0092. Each such adapter:
   - checks the response shape and stops with a clear error when it changes, instead of writing bad rows;
   - writes in its decision file that the shape may change without notice.

### 2. Not built now

These jurisdictions get no fast adapter task. Open States stays their only live source, where its own robots.txt check lets it run (decision 0043):

| Code | Why |
| --- | --- |
| AZ, TN, OK, DC | robots.txt blocks every generic agent from the source. Each needs written permission from the legislature first (asks list below). |
| RI | The only bill status host is disallowed. Votes alone are allowed, and a votes-only adapter can be a later task if wanted. |
| VT | The structured action and vote endpoints are disallowed, and `Crawl-delay` is 30 s. Journals give only a daily view, no better than Open States. |
| IL | The bulk files refresh once a night, and `Crawl-delay` is 10 s. That is not faster than the Open States run. |
| ID | Statuses change only when the day's journal posts. That is no faster than the 6-hour Open States run in practice. |

### 3. Questions for legislatures (the owner decides whether to send them)

Each of these would move a state up the list. None is sent from code, and none is assumed.
- **Permission or a feed:** Arizona Legislative Council, Tennessee Office of Legislative Information Services, Oklahoma Legislative Service Bureau, DC Council Secretary (LIMS), Rhode Island Legislative Data Center (`status.` host).
- **A robots.txt path:**
  - Wisconsin LTSB: `/feed/`, which would turn WI from 2 to 4.
  - Nebraska Clerk: `search_by_date.php`.
  - South Carolina LSA: `votehistory.php`.
  - Colorado: bill text downloads.
- **Use of an undocumented or unclear host:** Hawaii LRB (the `data.capitol.hawaii.gov` host), Montana Legislative Services Division (`api.legmt.gov`), Kansas KLISS (whether `/li/api/v13` will stay).
- **A legislature key, and a faster poll:** Utah. Its token is a free legislature key under decision 0045. The owner signs up and stores it as `UTAH_API_KEY`. Utah also asks that `billlist` be read at most once an hour, so a faster poll needs the legislature's consent.

## Ranked build order

The rank weighs two things:
- **Lobbyist demand.** This is an estimate, not a measurement. It comes from state size, how professional the legislature is, and how much lobbying it draws. Tier A: Congress, CA, TX, NY, FL, IL, PA. Tier B: OH, MI, NJ, MA, GA, NC, VA, MD, MN, WI, CO, AZ. Tier C: TN, MO, IN, LA, SC, AL, KY, OK, CT, OR, IA, KS, NV, UT. Tier D: every other state, DC and PR.
- **The gain over today.** This means the freshness the source can reach and how easy it is to build.

A blocked or no-gain state drops out (section 2). Two Tier A states have special cases:
- **California** has no live source at all today: its Open States scraper is not scheduled (decision 0043). So even a daily adapter is a large gain.
- **Florida** ranks lower because its best source reaches only about 1 hour.

| Rank | Task | Jurisdiction | Source | Freshness | Demand | Ease |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | K-105 | Shared framework | FTP fetcher, precedence entries, a freshness helper, a test kit | — | — | — |
| 1 | K-106 | US House floor and votes | Clerk floor XML; floor-driven House roll calls; Senate votes every 5 min | 2 to 5 min (House) | A | 5 |
| 2 | K-107 | NY | Open Legislation updates feed; Assembly votes | 5 min | A | 5 |
| 3 | K-108 | PA | palegis.us votes RSS and hourly history XML | 5 min / 1 h | A | 5 |
| 4 | K-109 | CA | pubinfo nightly zip | Daily (none today) | A | 4 |
| 5 | K-110 | TX | FTP history XML | 1 h | A | 4 |
| 6 | K-111 | MI | billupdate RSS and LITWebServices | 5 min | B | 5 |
| 7 | K-112 | NC | ChamberActionsByDay RSS | 5 min | B | 5 |
| 8 | K-113 | US schedules | Bills This Week, House committee meetings, Senate hearings | 15 to 30 min | A | 5 |
| 9 | K-114 | OH | SOLAR API | 5 min / 30 to 45 min | B | 4 |
| 10 | K-115 | GA | legis.ga.gov API | 5 to 10 min | B | 4 |
| 11 | K-116 | VA | LIS CSVs and the partner API | 15 min to 1 h | B | 4 |
| 12 | K-117 | NJ | DB zip (extends `nj_njleg`) | 1 h | B | 4 |
| 13 | K-118 | MD | legislation.json master list | 15 min to 1 h | B | 4 |
| 14 | K-119 | OR | OData API | 5 min | C | 5 |
| 15 | K-120 | AL | ALISON GraphQL | 5 min | C | 4 |
| 16 | K-121 | MA | API, tiered re-crawl (extends `ma_malegislature`) | 30 to 60 min | B | 3 |
| 17 | K-122 | CO | Sorted bill search | 15 min | B | 3 |
| 18 | K-123 | KS | bill_status dump and Atom | 5 min | C | 5 |
| 19 | K-124 | MS | allmsrs.xml | 5 min | D | 5 |
| 20 | K-125 | KY | Proceedings pages | 15 min | C | 3 |
| 21 | K-126 | MO | Senate Daily Actions; targeted House XML | 15 min / 1 h | C | 3 |
| 22 | K-127 | IN | IGA API (legislature key) | 15 min to 1 h | C | 3 |
| 23 | K-128 | FL | Citator PDFs and bill pages | About 1 h | A | 2 |
| 24 | K-129 | WI | Vote lists and a rotation | 5 min votes / 45 to 60 min | B | 2 |
| 25 | K-130 | MN | Journal-driven Revisor XML (extends `mn_legislature`) | Same day | B | 3 |
| 26 | K-131 | IA | Session Daily | 15 min | C | 3 |
| 27 | K-132 | UT | glen JSON (legislature key) | 1 h | C | 4 |
| 28 | K-133 | SC | Bill page rotation and journals | About 1 h | C | 2 |
| 29 | K-134 | LA | Re-crawl and the daily PDF | 45 min | C | 2 |
| 30 | K-135 | NV | NELIS re-crawl | 1 h | C | 2 |
| 31 | K-136 | AK | BASIS API | 5 min | D | 5 |
| 32 | K-137 | WY | wyoleg OData | 5 min | D | 5 |
| 33 | K-138 | NH | dynamicdatadump | 5 min | D | 5 |
| 34 | K-139 | ME | Breeze OData | 5 min | D | 4 |
| 35 | K-140 | AR | RecentActivities (extends `ar_arkleg`) | 5 to 15 min | D | 4 |
| 36 | K-141 | MT | api.legmt.gov | 5 to 15 min | D | 4 |
| 37 | K-142 | SD | sdlegislature API | 15 min | D | 4 |
| 38 | K-143 | DE | RSS and Daily Activity JSON | 5 to 15 min | D | 3 |
| 39 | K-144 | ND | Calendar-driven bill pages | 5 to 20 min | D | 3 |
| 40 | K-145 | HI | data. status reports (after the LRB answers) | 15 min | D | 3 |
| 41 | K-146 | CT | FTP CSVs (check the refresh rate first) | Hourly or daily | C | 4 |
| 42 | K-147 | NM | Directory listings and a re-crawl | 15 to 30 min | D | 2 |
| 43 | K-148 | NE | Agenda-driven pages | 15 min | D | 2 |
| 44 | K-149 | WV | Re-survey, then Bill_Status | 15 min if reachable | D | 2 |
| 45 | K-150 | PR | SUTRA probes and a re-crawl | 15 min new / daily | D | 2 |

Sessions start in January 2027 for most states. The Tier A and B tasks come first, so they can record live fixtures in the first weeks of session.

## Consequences

- Each adapter is its own task, `k-NN-<code>-fast` branch and pull request, with its own decision file. That file names the source, records the live check, and confirms the robots.txt lines on the day of the build.
- The order is a proposal. The owner may reorder it, and nothing in step 2 starts before the owner approves it.
- **Request load.** At 1 request per second per host, the per-host limits are separate. The worker server runs many adapters at once without breaking rule 12, because each has its own host. The cost is CPU and connections on the worker, which K-105 measures.
- **Bandwidth.** Bulk sources are heavy: KS is 8 MB a poll, MD 8 MB, HI 12 MB, NJ 175 MB on change, and CA 1.1 GB for the weekly full dump. These adapters must use conditional GETs and the slowest poll that meets their target.
- **Kept open:**
  - the Congress.gov key question (the owner's call);
  - the House floor deduplication rule (settled in K-106);
  - the asks to legislatures in section 3.
