# 0151 Fast adapter survey: second-read amendment

- Date: 2026-11-26
- Task: K-104 (amends decision 0149)

## Context

The owner approved the decision 0149 build order. They also asked for a check that each source really can't go faster than the survey said, because Kestrel should be at least as fast as the fastest competitors. State Affairs Pro claims "under 5 minutes", and LegiScan's paid tier claims 15 minutes.

Four audit passes ran on the evening of 2026-11-26. They covered:
- Congress;
- the states 0149 marked blocked or no-gain;
- the big states rated 15 minutes or slower;
- 16 smaller jurisdictions.

The method matched the survey's: one `robots.txt` per host, a few pages per host, at least 1 second apart (or the host's `Crawl-delay`), and a `Kestrel/0.1` survey User-Agent. Nothing was crawled or stored. No legislature was contacted. The notes are in `docs/reviews/fast-adapter-survey/audit/`.

The audit is a second read, not proof. It was Thanksgiving, so no posting lag could be measured live. Every task still re-checks its own source with live data before it builds (decision 0149, Consequences).

## Decision

### 1. Changes to existing tasks

Each row below changes the named task in `docs/TASKS.md`. Tasks not listed keep their 0149 plan.

The main pattern is in the third audit pass. 0149 often rated a state 30 to 60 minutes because it assumed a rotation through every bill. On a session day, only the bills on that day's floor calendars and committee agendas can take a floor or committee action. That is usually 20 to 150 bills, which a 1 request per second poll covers in 1 to 3 minutes. Introductions and referrals still come from the cheap list polls. Every other bill keeps the slower rotation as a backstop.

| Task | Jurisdiction | 0149 freshness | New freshness | What changed |
| --- | --- | --- | --- | --- |
| K-106 | US House floor | 2 to 5 min | **About 1 min** | `clerk.house.gov/floor/<YYYYMMDD>.xml` answers `If-None-Match` with a 0-byte 304. Poll it every 30 to 60 s. Target 2 min. |
| K-106 | US Senate votes | 30 to 60 min | Unchanged | Confirmed 40 to 60 min after close on one vote. |
| K-108 | PA | 5 min votes, 1 h actions | Adds House floor actions at adjournment | The House `/house/rss/session/reports` "Daily Session Update" posted 4 minutes after adjournment on 11/10. |
| K-110 | TX | 1 h | Unchanged | The allowed TLO RSS `todaysbillspassed` can serve as a passage hint (refresh rate unverified). The Senate floor-action pages sit under the disallowed `/tlodocs/`. |
| K-114 | OH | 5 min versions, 45 min actions | **5 min for calendared and agenda bills** | The SOLAR API lists calendars (`/calendars/house/`, `/calendars/senate/`) and pending committee meetings. Poll `/actions/` for those bills only. |
| K-116 | VA | 1 h, or 15 min with the key | **Seconds (push)** | The public LIS page listens on a keyless SignalR hub, `lis.virginia.gov/LegislationEvent/events` (`ReceiveEvent`). An anonymous negotiate returned 200. The CSVs and the keyless public history API fill gaps after a reconnect. The partner API key becomes optional. Target 5 min until the broadcast scope is seen in session. |
| K-118 | MD | 15 min to 1 h | **Floor 1 to 2 min**; committee 1 h | `POST /mgawebsite/FloorActions/CheckProceedingsChanged` (the page itself polls it every 15 s), then `GetProceedings/{chamber}`. The master list is hourly. |
| K-121 | MA | 30 to 60 min | **5 min for calendared and agenda bills** | Bills from the clerks' calendars and hearing agendas, polled through `DocumentHistoryActions`. |
| K-122 | CO | 15 min | **5 min** | The sorted search costs 1 to 2 requests a poll, so 15 minutes was a choice, not a bound. `/cable/` (ActionCable) is disallowed. |
| K-125 | KY | 15 min | **End of each legislative day** | The Legislative Record is compiled after each legislative day (quoted by a university guide; not seen on LRC's own site). A 15-minute poll only catches that compile sooner. This is slower than 0149 said. |
| K-126 | MO | 15 min Senate, 1 h House | **5 min Senate**; 1 h House | One `DailyActions?selectedId=YYYYMMDD` page lists every bill acted on that day. |
| K-128 | FL | About 1 h | **15 to 25 min for calendared bills** | Calendared bills on flsenate.gov at its 10 s `Crawl-delay`. Check first whether flhouse.gov `billsdetail.aspx` (not disallowed, no `Crawl-delay`) carries both chambers' history. |
| K-129 | WI | 45 to 60 min, votes 5 min | **5 min for calendared floor bills** | The proposal pages for floor-calendar and hearing-schedule bills. Notify is nightly, so too slow. |
| K-131 | IA | 15 min, votes next day | **5 min for actions**; votes next day | One fragment request, `sessiondaily?action=getSessionDailyBills&layout=false`, of about 30 KB. |
| K-132 | UT | 1 h | **5 min for a watch set of 30 or fewer bills**; 1 h for the rest | Keyless per-bill JSON, `le.utah.gov/data/{session}/{bill}.json`, with ETag, millisecond action times and vote counts. |
| K-133 | SC | About 1 h | **5 to 10 min** | `statusact.php` (allowed) is a date-range change list with full histories: 2 POSTs a poll. |
| K-134 | LA | 45 min | **5 to 15 min, if the daily PDF is rewritten during the day** | Conditional GETs on `lastlegs/h{MMDD}.pdf` and `s{MMDD}.pdf`. Their late-afternoon stamps suggest same-day writes (unverified). |
| K-138 | NH | 5 min, votes next day | **Vote totals in 5 min** | `Docket.txt` carries "RC 305-12" entered within minutes. Senate member positions come the next morning. When House member positions arrive is unknown. |
| K-142 | SD | 15 min | **5 min** (1 to 2 min possible) | `GET /api/Bills/BillStatus/{SessionId}` returns every bill and action in one 3.7 MB response, cached 60 s. |
| K-143 | DE | 5 to 15 min | **5 min** | The `/json/DailyRecords/*` endpoints are now seen in the page source. |
| K-144 | ND | 5 to 20 min | **5 min, if the files regenerate in session** | A documented keyless JSON API: `/api/assembly/{asm}/data/bills.json` and `roll_call.json`, with `Last-Modified`. |
| K-145 | HI | 15 min | **5 to 10 min** | 4 requests a poll. The 2026 session moves to the site's Archives on 2026-11-30, so the fixtures may come from the archive. |
| K-146 | CT | Hourly or daily | **Hourly (confirmed)** | The files regenerate on the hour, even on a holiday. Poll at 5 past. |
| K-147 | NM | 15 to 30 min | Unchanged; try one shortcut | One `Legislation_List` postback may return every bill's action string (unverified). |
| K-150 | PR | 15 min new measures, daily actions | **5 to 15 min for actions** | SUTRA `/medidas?fecha_evento_desde=…&fecha_evento_hasta=…` is an event-date change list. |

Confirmed with no change: CA (daily; leginfo is behind Cloudflare), NJ (the DB zip is hourly), MN (date-only, journal-driven), NV (1 h), NE (bound by the 3 s `Crawl-delay`), IN (still open). WV's hosts still time out.

### 2. New tasks

0149 section 2 is replaced for OK, IL, RI, ID and VT. Each gets a task:

| Task | Jurisdiction | Source | Freshness | Place in the order |
| --- | --- | --- | --- | --- |
| K-151 | US Senate floor | The LIS floor XML at its new path, `senate.gov/legislative/LIS/floor_activity/<MM_DD_YYYY>_Senate_Floor.xml`. A Periodical Press Gallery hint only if the owner approves it (below). | Next morning (8:45 to 9:40 AM) for the record; 5 to 10 min for a hint | Right after K-106 |
| K-152 | OK House floor votes | `former.okhouse.gov/Legislation/ShowVotes.aspx` (no robots.txt). Its rows carry the action and result. | About 5 min | After K-120 |
| K-153 | RI votes and text versions | `votes.rilegislature.gov` floor votes; the `webserver.rilegislature.gov/BillText26/` indexes | About 15 min | After K-143 |
| K-154 | IL intraday last actions | `ilga.gov/documents/reports/static/Bill Synopsis-All Introduced Bills-with Last Action-<Weekday>.pdf`, rebuilt during the day, by conditional GET at the 10 s `Crawl-delay` | 1 to 2 h (the cadence is unverified) | After K-113 |
| K-155 | ID | The status list page, diffed every 15 min | 15 min after the journal posts, which is hours ahead of Open States | After K-148 |
| K-156 | VT milestones | The allowed `/bill/passed/`, `/bill/released/` and `/bill/bills-in-out-committee/` lists, and `committee/loadHistoryByBill`, at the 30 s `Crawl-delay` | 10 to 30 min for milestones, if the pages are rendered on the server | After K-155 |
| K-157 | Official email alerts | An inbound-email adapter | Unverified | Only when the owner approves (below) |

These rules apply to the new tasks:
- **The places follow the approved order.** They don't move any existing task. SC (K-133) and SD (K-142) now look easier and faster than their ranks assumed. Moving them up is the owner's call.
- **K-151 hint.** The Periodical Press Gallery log is free and keyless, from a Senate Sergeant at Arms office, at `wp-json/wp/v2/posts` with `modified_gmt`. It is not the official record, and decision 0092 approves a source in advance only when it matches the chamber's own record. So K-151 builds the LIS XML part first. Alerting on a hint, and how BILLSTATUS later confirms it, waits for the owner.
- **K-154 rate.** The IL `robots.txt` comment asks automated systems to prefer the FTP repository. K-154 polls one PDF at most every 15 minutes and records that choice in its decision file. It also asks LIS (owner's ask list) whether 5 minutes is acceptable.
- **K-156 check first.** If the VT list pages fill from a disallowed loader, K-156 closes with a note instead of building.
- **K-157 accounts.** Every official email alert needs an account that the owner creates and holds:
  - KY Bill Watch
  - CT CGA Bill Tracking
  - DE Notification Service
  - NJ bill subscriptions
  - the AZ Bill Status Inquiry alerts
  - RI Bill Tracker (hourly)
  - OK LENS
  - UT tracking

  No speed is verified for any of them. The NJ and RI alerts look most worth a test in session. K-157 waits for the owner to pick which accounts to create. No code signs up for anything.

### 3. Still the owner's call

- **The Congress.gov API key (decision 0045).** The audit measured it 3.3 and 5.05 hours ahead of BILLSTATUS, and it has no `/senate-vote` endpoint. It is hours behind the floor in both chambers, and always behind the Clerk for the House. Nothing in the order depends on it.
- **Tennessee.** `api.capitol.tn.gov` is the General Assembly's own REST API, with no robots.txt, and takes a legislature-issued token (decision 0045). It says it is "not currently accepting new users". The ask moves from permission to a token. No task is added until a token exists.
- **The asks.** The new and sharper asks are listed in `audit/blocked.md` and `audit/bigstates.md`:
  - VA DLAS: may we hold one SignalR connection, and does it broadcast every bill?
  - TX TLC: may we read the `/tlodocs/` floor-action pages?
  - CO: may we use `/cable/`?
  - SC LSA: may we read `/dashboard/`, the live floor boards?
  - IL LIS: may we poll the report PDFs every 5 minutes, and could the FTP sync run during the day?
  - the TN token;
  - OK: confirm we may poll `former.okhouse.gov`.

  The owner has the drafts. Nothing is sent from code.
- **Cron.** None of this changes decision 0149 section 1 rule 8. No cron line is deployed without the owner's word.

## Consequences

- Each changed task's freshness target and "Done when" line in `docs/TASKS.md` now follows section 1. Each task's own decision file records the live re-check.
- Several adapters now read a day's calendars and agendas first. The first adapter that needs this (K-114, OH) builds it as a small shared helper in `kestrel_ingest/fast/`, and the later ones reuse it.
- VA is the first push source. Its runner holds one long-lived connection rather than polling, so K-116 also settles how a push runner fits the cron and `flock` layout (decision 0149 section 1 rule 1).
- Against the competitors: Congress (House floor), VA, MD floor, OR, WA, MI, NC, KS, MS, AK, WY, SD, ND, DE, IA, OH, MA, CO, WI floor and MO Senate can reach 5 minutes or better from official free sources. CA, TX, NJ, MN, CT, NV and KY stay bound by their sources' own cadence. A competitor on the same free sources is bound the same way (unverified).
