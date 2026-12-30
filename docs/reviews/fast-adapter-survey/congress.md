# US Congress: fast-adapter source survey

Surveyed 2026-11-26 (Thanksgiving; both chambers in pro forma, so live behavior was measured from
files posted on Nov 17 to 24). "Seen" means fetched in this survey; "(unverified)" means from
memory or a secondary source. All timestamps Eastern unless marked UTC.

What runs today (`services/ingest/src/kestrel_ingest/congress/`):
`govinfo-billstatus` (BILLSTATUS batch RSS, cron every 10 min, target 30 min after a batch) and
`us-votes` (House Clerk `evs/<year>/rollNNN.xml` probed one by one until a not-posted reply,
Senate `vote_menu_<congress>_<session>.xml`, cron every 15 min, target 60 min). A vote that
arrives before its bill waits for the next BILLSTATUS batch (decision 0015).

Session calendar: Congress is full-time and biennial (the 119th runs Jan 3, 2025 to Jan 3, 2027),
in session most weeks January to July and September to mid-December. Size of the 119th so far:
about 11,100 H.R., 5,800 S., plus resolutions, so roughly 19,000 measures (from bill numbers seen).

## 1 House Clerk: floor proceedings XML and roll call XML

- **Sources (seen).**
  - Per legislative day: `https://clerk.house.gov/floor/<YYYYMMDD>.xml` (linked from
    `https://clerk.house.gov/FloorSummary` as "Download this Day"). Root `legislative_activity`;
    each `floor_action` has `act-id` (the same action codes BILLSTATUS uses, e.g. H37300 for
    passage under suspension), `unique-id`, `update-date-time`, `action_time for-search`,
    `action_item` (the measure, e.g. "H. Res. 780") and the description, which names the roll
    call ("(Roll no. 4)"). `legislative_day_finished` says when the day closed.
  - Session bulk: `https://clerk.house.gov/floor/HDoc-119-2-FloorProceedings.xml` (2.4 MB,
    148 days, 5,546 actions; `lastBuildDate` 2026-11-25T02:00, so rebuilt nightly).
  - RSS: `https://clerk.house.gov/Home/Feed` (application/rss+xml, "House Floor Proceedings",
    one item per floor action of the current or last legislative day, with `a10:updated`).
  - Page-internal endpoints `/FloorSummary/ViewFloors|ViewBills|ViewVotes|ViewFloorActions?date=`
    (HTML fragments; not needed).
  - Roll calls: `https://clerk.house.gov/evs/<year>/roll<NNN>.xml`. Not-posted reply is HTTP 200
    with `<xml>Error sanitizing file "roll330.xml"...</xml>` (seen). HEAD returns 405 and GET
    has no Last-Modified, so the file itself gives no posting time.
- **Posting speed (seen, from the bulk file).** For all 5,546 actions, `update-date-time` minus
  `action_time`: median 0.2 min, p75 1.5 min, p90 15 min. The day file is edited live during
  session. For the 327 actions that carry a roll call result the last edit was median 22 min,
  p75 39 min after the action time (the vote is open about 5 to 15 min, so the result text lands
  roughly 5 to 25 min after the vote closes). `update-date-time` is the last edit, so these are
  upper bounds. Day file headers: `Last-Modified` and `ETag` present, `cache-control: no-cache`.
  Roll call XML lag after close: minutes (unverified; no timestamp on the file). The floor XML
  "Roll no. N" text is the cheapest signal that roll N exists.
- **robots.txt.** `https://clerk.house.gov/robots.txt` is 404: no rules, everything allowed.
- **Cost at 1 req/s.** One GET of today's day file per poll (3 KB on a pro forma day, about
  50 to 150 KB on a busy day (unverified)); add the roll call files the floor file names (1 each).
  Quiet poll 1 s; a day with 20 votes adds 20 s once.
- **Freshness.** Floor actions 2 to 5 min with a 2 min poll; House roll calls about 5 to 10 min
  after close if the probe is driven by the floor file instead of a 15 min cron.
- **Ease 5.** Documented-looking XML, stable URLs, action codes shared with BILLSTATUS.
- **Notes.** Floor descriptions differ slightly from the BILLSTATUS text for the same action
  (BILLSTATUS adds "(2/3 required)" and a separate LoC "Passed/agreed to in House" row), so
  rule 8's `action_hash` will not match across the two. Dedup by (date, act-id/actionCode,
  chamber) or store floor rows as a separate source event type; needs a decision.

## 2 docs.house.gov: Bills This Week and the Committee Repository

- **Sources (seen).**
  - Atom: `https://docs.house.gov/BillsThisWeek-RSS.xml` ("Majority Leader/Committee on Rules";
    `updated` 2026-11-25T11:59; 2,247 entries back to 2020, one per weekly update, e.g. "Week of
    Nov 30, 2026 - Update 1").
  - Week XML: `https://docs.house.gov/floor/Download.aspx?file=/billsthisweek/<YYYYMMDD>/<YYYYMMDD>.xml`.
    Root `floorschedule` with `update-date`, a `publish-dates` list (8 publishes for the week of
    Nov 16), and `floor-item` rows (`legis-num`, `add-date`, `remove-date`, text PDFs/XML of the
    version to be considered).
  - Committee meetings, per committee: `https://docs.house.gov/Committee/RSS.ashx?Code=<WM00|AP00|...>`
    (RSS 2.0, item per meeting, `enclosure` = meeting XML). Meeting XML e.g.
    `https://docs.house.gov/Meetings/WM/WM00/20260916/119574/HMKP-119-WM00-20260916.xml`:
    `meeting-type` (HHRG hearing, HMKP markup), `current-status`, `update-date`, `publish-dates`,
    `legis-num`, `amdt-num`, `vote-num`, witness and document files. There is no all-committees
    feed (`RSS.ashx` with no code redirects to an error page).
  - Weekly HTML calendar: `https://docs.house.gov/Committee/Calendar/ByWeek.aspx` (fallback).
  - `majorityleader.gov` has the leader's schedule pages in HTML; docs.house.gov carries the same
    floor schedule as XML, so it is not needed. Its robots.txt only blocks print, thank-you, and
    preview paths.
- **Posting speed.** Bills This Week: first publish the Wednesday or Thursday before the week,
  then several updates (seen: Nov 11, 12, 13 x3, 17 x2, 18). Committee meetings: House rules
  require one week's notice for hearings (unverified), and each change republishes the XML with a
  new `publish-date`. Markup results (`vote-num`) post same day to days later.
- **robots.txt.** `https://docs.house.gov/robots.txt` is 404: everything allowed.
- **Cost.** Bills This Week: 1 Atom request per poll, plus 1 per changed week (usually 1).
  Committees: about 22 committee RSS requests per poll (22 s), plus 1 per changed meeting. A poll
  every 15 to 30 min is ample.
- **Freshness.** 15 min for the floor schedule; 30 min for committee meetings.
- **Ease 5.** XML with publish dates; the only cost is one feed per committee.
- **Notes.** Kestrel's schema stores hearings; this is the official House source. The Atom feed
  is not sorted newest first (entries back to 2020 come first), so parse all entries.

## 3 Senate: floor activity and roll call XML

- **Sources.**
  - LIS floor page `https://www.senate.gov/legislative/floor_activity_pail.htm` (seen): a webcast
    frame plus a short "Previous Meeting" summary from `floor_schedule.xml`; the next convening
    comes from `https://www.senate.gov/legislative/schedule/floor_schedule.json` (seen, has
    `lastUpdated`). No live action list.
  - LIS daily floor activity files `https://www.senate.gov/legislative/LIS/floor_activity/<YYYY>/<MM_DD_YYYY>_Senate_Floor.xml`,
    indexed at `.../floor_activity/all-floor-activity-files.htm` (seen). The index lists 2014 to
    Dec 30, 2025 only, and the Nov 20, 2026 file redirects to the 404 page. So in 2026 these
    are not posted, or they moved (unknown).
  - Senate Daily Press Gallery, `https://www.dailypress.senate.gov/` (seen). This is a Senate
    office (staffed under the Sergeant at Arms; contact on the page is
    `Senate_Press_Gallery@SAA.Senate.gov`). It posts one entry per day with timestamped floor
    updates ("4:44 p.m. By a vote of 48 to 31, the Senate invoked cloture on..."), plus wrap-up
    UC actions by bill number (e.g. "S.Res.969"). WordPress: `https://www.dailypress.senate.gov/feed/`
    and `wp-json/wp/v2/posts` (200, keyless) with `modified_gmt`. It is a press service, not the
    Senate's official record (the Journal and Congressional Record are). Free text, not structured.
  - Periodical Press Gallery `https://www.periodicalpress.senate.gov/` is similar WordPress (robots seen;
    content not checked).
  - Party cloakrooms (not the official record): Democrats `https://www.democrats.senate.gov/floor`
    with `/floor/feed` and daily "Wrap Up for <date>" posts (seen); Republicans
    `https://www.republican.senate.gov/` with `/feed/` (the `/floor-updates/` path is 404; floor
    page path unverified). These are partisan caucus sites run by party staff.
  - Roll calls (in use): menu `https://www.senate.gov/legislative/LIS/roll_call_lists/vote_menu_119_2.xml`
    and votes `.../LIS/roll_call_votes/vote1192/vote_119_2_<NNNNN>.xml` (each has `vote_date` and
    `modify_date`; Apache with Last-Modified and ETag).
- **Senate roll call lag (seen, Nov 20).** Vote 278: began 4:34 PM, result announced 4:44 PM
  (Daily Press), LIS `modify_date` 5:10 PM, menu Last-Modified 5:35 PM. Vote 279: began 4:45 PM,
  announced 5:11 PM, `modify_date` 5:29 PM, file Last-Modified 5:50 PM. Vote 270 (9:30 PM Nov 19)
  had `modify_date` 11:33 AM the next day. So XML appears about 20 to 50 min after close in the
  day, and the next morning for late-night votes. Daily Press posted each result within minutes
  (its entry for that day was last modified 5:30 PM, 17 min after the 5:13 PM adjournment).
- **robots.txt.** `https://www.senate.gov/robots.txt` redirects (302) to the 404 page: no rules.
  dailypress, periodicalpress, and republican.senate.gov: `User-agent: *` / `Disallow:` (all
  allowed). democrats.senate.gov: `User-agent: *` / `Disallow: /*.js$`.
- **Cost.** Vote menu: 1 request per poll + 1 per new vote (in use). Daily Press:
  1 `wp-json` request (`?per_page=1&_fields=id,modified_gmt,link`) per poll, + 1 page when it changed.
- **Freshness.** Senate roll calls: XML-bound, so about 30 to 60 min in the day; a 5 min menu poll
  with ETag would cut our part to about 5 min. Senate floor actions: no official structured
  live source found; Daily Press could give 5 min alerts on free text, which is risky.
- **Ease.** Roll calls 5. Senate floor actions 2 (free text on a press-gallery blog, not the
  official record).

## 4 govinfo (GPO)

- **Sources (seen).**
  - RSS (keyless): `https://www.govinfo.gov/rss/billstatus-batch.xml` (in use; 100 items, each a
    batch that lists changed BILLSTATUS file URLs), `https://www.govinfo.gov/rss/bills.xml` (new bill
    text versions, e.g. "H.R. 11133 (IH)"), `https://www.govinfo.gov/rss/crec.xml` (Congressional
    Record issues). Feed index at `https://www.govinfo.gov/feeds` (unverified page name).
  - Bulk: `https://www.govinfo.gov/bulkdata/BILLSTATUS/119/hr/BILLSTATUS-119hr4464.xml`; JSON directory
    `https://www.govinfo.gov/bulkdata/json/BILLSTATUS/119/hr` (4 MB for hr, has per-file modified times).
  - Link service (keyless): `https://www.govinfo.gov/link/bills/119/hr/4464?link-type=xml` returns a 302 to
    the newest version, `.../content/pkg/BILLS-119hr4464eh/xml/BILLS-119hr4464eh.xml`.
  - Sitemaps: `https://www.govinfo.gov/sitemap/bulkdata/BILLSTATUS/sitemapindex.xml` (one sitemap per
    congress and type, with `lastmod`), plus BILLS and CREC sitemap indexes. Good for audits, not polls.
  - API `https://api.govinfo.gov/` (`/published/<date>?collection=BILLS`, `/collections/<c>/<since>`)
    needs an api.data.gov key (401 without one; seen). Same key question as section 5, except GPO
    is a legislative-branch agency (it serves Congress), not the legislature itself.
- **Posting speed (seen).** BILLSTATUS batches: 100 batches from Nov 10 to 27, median gap 3.98 h,
  p90 4.5 h, max 14.6 h; median 17 files per batch, max 279. Example: H.R. 4464 passed the House
  9:43 AM Nov 19 (roll 327). The next batch that had its file was 3:32 PM (5.8 h later). BILLSTATUS
  is generated from Congress.gov data, which LoC states refreshes the morning after a session
  (section 5), so a floor action often reaches BILLSTATUS 6 to 24 h later. Bill text: the BILLS feed
  updates once a day around 1 AM (pubDates 06:11 to 06:22 UTC). The API sample shows bills dated
  Nov 20 published on Nov 26, so introduced text lags 3 to 6 days, and engrossed text 1 to 3 days
  (unverified). CREC: next morning (feed modified 5:10 AM Nov 25 for the Nov 24 session).
- **robots.txt (seen).** `User-agent: *` disallows only `/core/`, `/profiles/`, admin/user/node paths,
  `/search/`, `/app/search/*`, and some READMEs; no Crawl-delay. `/rss/`, `/bulkdata/`, `/content/`,
  `/link/`, and `/sitemap/` are allowed. The file lists the BILLS, CREC, and bulkdata sitemaps.
- **Cost.** Each feed: 1 request per poll + 1 per listed file. A 279-file batch is 279 s at 1 req/s.
- **Freshness.** Bounded by GPO: BILLSTATUS about 4 h after LoC; text daily.
- **Ease 5.**

## 5 Congress.gov API (api.congress.gov/v3)

- **What it gives (seen, with the public `DEMO_KEY`, 5 calls).**
  - `GET /v3/bill/119?fromDateTime=2026-11-25T00:00:00Z&toDateTime=...&sort=updateDate+desc`
    returned `count: 285` with `updateDate` and `latestAction`. List `updateDate` is a date only;
    item level has a timestamp. LoC docs: `updateDate` is when Congress.gov changed the record (not
    a legislative date), and `updateDateIncludingText` also counts text.
  - `GET /v3/bill/119/hr/4464/actions` returns the same rows as BILLSTATUS (`actionCode` H38310,
    `actionTime` 09:43:54, `sourceSystem` "House floor actions").
  - Also `/v3/house-vote/119/2` (House roll calls with `startDate`, `updateDate`, and `sourceDataURL`
    back to clerk.house.gov) and `/v3/committee-meeting/119/house` (with `updateDate` timestamps).
    Other endpoints (amendment, summaries, committee-report, daily-congressional-record, nomination)
    are unverified here.
- **Rate limit.** 5,000 requests per hour per key (LoC README). Headers `x-ratelimit-limit` and
  `x-ratelimit-remaining` (DEMO_KEY showed 10). Over the limit returns 429 (api.data.gov manual).
- **Lag compared to BILLSTATUS.** It reads the same Congress.gov database that GPO exports as
  BILLSTATUS. So it should lead BILLSTATUS by up to one batch gap (about 4 h), but not the floor:
  LoC's coverage page (read via a mirror; congress.gov returned 403 to us) gives an estimated
  "8:00 a.m." update for Actions, and says current data is usually updated the morning after a
  chamber adjourns. House floor rows sometimes appear the same day (unverified). For speed it is
  inferior to the Clerk floor XML.
- **robots.txt.** `api.congress.gov/robots.txt` returns 403 `API_KEY_MISSING` (the path needs a key).
  For `www.congress.gov`: `User-agent: *`, `Crawl-delay: 2`, disallows `/search`, `/quick-search`,
  `/advanced-search`, query strings `q=`/`r=`/`s=`, `/account`, and `/lac`. It blocks named AI bots in
  full (including ClaudeBot, Claude-User, anthropic-ai). A `Kestrel/` agent falls under `*`.
- **Cost.** 1 list request per poll (limit up to 250, unverified) + 1 actions request per changed
  bill (+1 for text versions). 100 changed bills = about 101 s. 5,000/h allows a 5 min poll easily.
- **Freshness.** 5 to 15 min after Congress.gov changes, which is itself hours behind the floor.
- **Key: does it count as "a free API key that a legislature issues itself" (rule 1, 0045)?**
  Facts for "yes":
  - The API and its data are run by the Library of Congress, a legislative-branch agency that
    serves Congress (Congress.gov is LoC's official legislative information service, built for
    and with the House and Senate). The key is free and given to anyone who signs up, with no
    review and no payment.
  - The signup starts at `api.congress.gov/sign-up/`, linked from LoC's own GitHub README; the
    key is used only to meter use (5,000/h).
  - govinfo (GPO, also legislative branch) uses the same api.data.gov keys, so this is the
    standard federal pattern, not a commercial gate.
  Facts for "no":
  - The key is minted and held by api.data.gov, a shared key service on data.gov, which is
    "an official website of the GSA's Technology Transformation Services": an executive-branch
    service, not the legislature. One key works across many agencies' APIs.
  - LoC is not the legislature. It is a support agency, like GPO, and the chambers' own data
    (Clerk XML, Senate LIS XML) is published keyless. Decision 0045's precedent keys (DC, IN, NY, VA)
    are each issued by the legislature's own staff office.
  - Without a key, the source is unusable, and an LoC or GSA policy change could cut it off
    (decision 0045 handles this by skipping, not failing).
  - The tech spec (line 34) names "called ... the Congress.gov API on every ingestion run" as a
    StatePulse mistake. That was about a run-time dependency, and the same facts hold here.
  Everything it carries is also in keyless BILLSTATUS, about 4 h later.

## 6 Committee hearing schedules

- **Senate (seen).** `https://www.senate.gov/general/committee_schedules/hearings.xml`, root
  `css_meetings_scheduled`, about 16 meetings, each with `identifier`, `last_update_iso_8601`,
  `cmte_code` (SSFR00), `type` (Open Hearing, Open Business Meeting), date, time, room, `matter`,
  `video_url`, and `Documents`. Last-Modified 8:00 PM Nov 26 (rebuilt about hourly or on change,
  unverified). Senate Rule XXVI asks for one week's notice (unverified). Per-committee HTML pages
  carry witnesses; not needed. robots: none (see section 3). Cost: 1 request per poll. Freshness: 30 min.
  Ease 5. It does not list bill numbers as fields; bills appear in `matter` text.
- **House (seen).** docs.house.gov committee RSS and meeting XML (section 2), with `legis-num`
  fields. Congress.gov `/committee-meeting` has the same events with `updateDate` (keyed).

## Summary table

| Source | Change list? | Actions lag | Votes lag | robots OK? | Freshness | Ease |
| --- | --- | --- | --- | --- | --- | --- |
| Clerk floor day XML + RSS | yes (one live file, per-action update time) | median under 1 min | result text 5 to 25 min after close | yes (no robots) | 2 to 5 min | 5 |
| Clerk `evs` roll XML | probe (no timestamp) | n/a | minutes (unverified) | yes | 5 to 10 min if driven by floor XML | 5 |
| docs.house.gov Bills This Week | yes (Atom + publish-dates) | days ahead (schedule) | n/a | yes (no robots) | 15 min | 5 |
| docs.house.gov committee RSS + meeting XML | yes (22 feeds) | days ahead | markup votes same day+ | yes | 30 min | 5 |
| Senate vote menu XML | yes | n/a | 20 to 50 min, late votes next morning | yes (no robots) | 30 to 60 min (source-bound) | 5 |
| Senate Daily Press Gallery | yes (wp-json `modified_gmt`) | minutes (free text) | minutes (free text) | yes | 5 min | 2 |
| Senate party cloakrooms | RSS | end of day (wrap-up) | text only | yes | daily | 2, not official |
| Senate hearings.xml | yes (`last_update`) | days ahead | n/a | yes | 30 min | 5 |
| govinfo BILLSTATUS RSS (in use) | yes | about 6 to 24 h | via actions | yes | 4 h (GPO) | 5 |
| govinfo BILLS / CREC RSS | yes | text 1 to 6 days; CREC next morning | n/a | yes | daily | 5 |
| Congress.gov API | yes (`fromDateTime`, `sort=updateDate`) | hours (morning after per LoC) | House votes listed | API needs key; www robots blocks AI bots by name | 5 to 15 min after LoC | 4, key question |

## Proposed Congress fast adapters

1. **House floor (Clerk `floor/<YYYYMMDD>.xml`)**: adds live House floor actions by bill, keyed by
   act-id, hours before BILLSTATUS, and names each new roll call; 2 to 5 min in session; 1 request
   per poll (+1 per new roll call).
2. **House roll calls driven by the floor file (existing `us-votes` House half, rewired)**: fetches
   roll N as soon as the floor XML cites it instead of a 15 min blind probe; 5 to 10 min after
   close; 0 extra list requests, 1 per new vote.
3. **Senate votes on a tighter poll (existing Senate half, 5 min with ETag/If-Modified-Since)**:
   cuts our share of the lag from up to 15 min to 5 min; source still 20 to 50 min after close;
   1 request per poll + 1 per new vote.
4. **House floor schedule (docs.house.gov Bills This Week Atom + week XML)**: adds "scheduled for the
   floor this week" and the version to be considered, days ahead; 15 min; 1 request per poll + 1 per
   changed week.
5. **House committee meetings (docs.house.gov `RSS.ashx?Code=` x about 22 + meeting XML)**: adds House
   hearings and markups with bill numbers, status changes, and markup vote references; 30 min;
   about 22 requests per poll + 1 per changed meeting.
6. **Senate committee meetings (`hearings.xml`)**: adds Senate hearings and business meetings with
   change times; 30 min; 1 request per poll.
7. **govinfo bill text (`rss/bills.xml`)**: adds new text versions, daily, as GPO posts them (pairs
   with decision 0046's text work); daily; 1 request per poll + 1 per new version.
8. **Optional, owner's call: Senate Daily Press Gallery log (wp-json)**: the only near-live Senate
   floor signal found; free text from a press office, not the official record, so best used as a
   "something happened on S. NNN" hint until BILLSTATUS confirms; 5 min; 1 to 2 requests per poll.
9. **Not proposed without a rule 1 decision: Congress.gov API change list**: would cut the BILLSTATUS
   lag by up to about 4 h; 5 to 15 min after LoC; 1 list request + about 1 to 2 per changed bill.
