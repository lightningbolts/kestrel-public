# Fast-adapter survey audit: big states rated 15 min or slower

- Date: 2026-11-26 (evening PT, 2026-11-27 ~02:00 GMT). Thanksgiving; no legislature in session, so posting lag can't be measured live anywhere.
- Method: curl with `Kestrel/0.1 (survey)`, one robots.txt per host, a few pages per host, at least 1 s between requests (10 s on flsenate.gov), plus web search. Nothing crawled, nothing in the repo changed. Raw fetches were kept outside the repo.
- "(unverified)" marks anything I did not see in a response myself.
- Targets: State Affairs Pro "under 5 minutes", LegiScan paid 15 min, ours 5 min.

## Headline findings

1. **VA has a keyless live push feed the survey missed.** The public LIS bill page opens an ASP.NET SignalR hub at `https://lis.virginia.gov/LegislationEvent/events` and listens for `ReceiveEvent` (new bill-history events). It needs no key. An anonymous `POST .../LegislationEvent/events/negotiate?negotiateVersion=1` returned 200 with WebSockets, SSE and LongPolling. The client drops events whose `LegislationID` doesn't match its bill, which suggests the hub broadcasts every event to every client (unverified until session). There is also a hub for the current floor item, `/Calendar/currentitem` (`GetCalendarCurrentItem`), whose negotiate also returned 200 anonymously. **Expected freshness: seconds.**
2. **MD has a live floor-proceedings page.** `/mgawebsite/FloorActions/FollowBothChambers` polls `POST /mgawebsite/FloorActions/CheckProceedingsChanged` every 15 s (`var timer = 15000`). When it gets `ProceedingsChanged`, it reloads `GET /mgawebsite/FloorActions/GetProceedings/{house|senate}`. The Senate page showed "Proceedings Last Updated: 11/12/2026 4:30 PM". Separately, the site's download box says the master list is "*Updated hourly" (verified), and `Last-Modified` moved from 00:35 to 01:40 GMT.
3. **The survey's rate-limit bounds are often too pessimistic.** Several "30–60 min" ratings (OH, MA, WI, CO) assume we must rotate through every bill. We only need to poll the bills on that day's floor calendar and committee agendas, usually 20 to 150 bills, which takes 1 to 3 minutes at 1 request per second. That gives about 5 minutes for most events that matter to lobbyists. Intro and referral events are found by the existing cheap list polls.
4. **No new fast source turned up for CA, TX, FL, NJ, MN, IN.** Each is bounded by the source's own cadence, by robots.txt, or by a crawl delay. Details are below.
5. **Email alerts as a push channel.** None of the alert services I found posts its delivery speed:
   - TX MyTLO alerts need a login and fire on "significant actions".
   - NJ `/api/billSubscriptions/addSubscription` takes a bill and an email, with no login seen in the JS.
   - WI Notify is described as nightly.
   - FL Senate Tracker needs signup.

   An inbound-email adapter is possible in each case, but every arrival time is (unverified). Only NJ looks worth a test subscription during session.

## Per state

### CA California — survey: daily → confirmed daily
- **Re-checked:**
  - `leginfo.legislature.ca.gov/robots.txt` still returns a 403 Cloudflare "Just a moment..." challenge, so we can't read it and the site is closed to us.
  - The downloads listing still shows the incremental `pubinfo_<Day>.zip` stamped 21:20 every night.
- **Candidates checked:**
  - **Assembly Daily File** (`www.assembly.ca.gov/schedules-publications/daily-file`) is a server-rendered agenda ("No Bills on the Floor Data at this time"). It is not a results feed. The page preconnects to `webapi.assembly.ca.gov`, which serves a RHEL test page at `/` and has no robots.txt (404). I found no endpoint for it in the page JS.
  - **Assembly Daily Journal PDFs** (`clerk.assembly.ca.gov/sites/clerk.assembly.ca.gov/files/adjMMDDYY.pdf`) are the official roll-call record, posted after the day. The copy I saw had `Last-Modified` 2026-06-11 for the 5/27 session, but that is a later revision. The first-post lag is (unverified).
  - **Senate** (`www.senate.ca.gov`): only the daily file and journal.
  - **"Subscribe to bill" on leginfo** is behind the same Cloudflare wall (unverified).
- **robots:** assembly, senate and clerk hosts have a Drupal default `User-agent: *` file that disallows only `/core/`, `/profiles/` and admin paths, so the agenda and journal pages are allowed.
- **Best source:** still the downloads.leginfo nightly zip, 1 request a night. The next-day journal PDF can add roll calls, but no sooner.
- **5 min reachable? No.** Bounded by the source: Leg Counsel exports nightly, and the live site is behind a bot wall. The fix is to ask Leg Counsel for bot access to leginfo or for an intraday export.

### TX Texas — survey: 1 h, votes next day → confirmed 1 h
- **Candidates checked:**
  - **Senate Floor Action pages** (`capitol.texas.gov/tlodocs/<sess>/calendars/html/S6YYYYMMDD.htm`, titled "Senate Floor Action for <date>") are a same-day floor log, but they sit under `Disallow: /TLODOCS/`. The server is IIS, so that path is case-insensitive in practice. I did not fetch them. Ask TLC.
  - **TLO RSS** (`/MyTLO/RSS/RSSFeeds.aspx`, allowed) lists exactly 10 feeds and none is per-bill or per-action: `todaysbillanalyses`, `todaysbillspassed`, `todaysbilltext`, `todaysfiledhouse`, `todaysfiledsenate`, `todaysfiscalnotes`, `upcomingcalendarshouse`, `upcomingcalendarssenate`, `upcomingmeetingshouse`, `upcomingmeetingssenate`. `todaysbillspassed` could be a passage hint; its refresh rate is (unverified).
  - **house.texas.gov JS API** has only `/api/GetFiledBills`, `/api/GetVideoEvent(s)`, `/api/getCommitteeMeetings/` and member endpoints. `GetFiledBills` returned 89th 2nd-called-session bills (`no-cache`), not live data. There is no floor-action endpoint.
  - **MyTLO bill alerts:** email on "significant actions", login required, delivery frequency undocumented (unverified).
- **robots:**
  - house.texas.gov: Cloudflare-managed, `User-agent: *` `Allow: /` with `Content-Signal: search=yes,ai-train=no`.
  - senate.texas.gov: `User-agent: *` disallows only `/_assets /bin /kids /hola /tsn /memberForm.php`.
  - capitol.texas.gov: the list in the survey; `/MyTLO/RSS/` is allowed.
  - `ftp.legis.state.tx.us/bills/90R/` lists `analysis billhistory billtext documents fiscalnotes reports witlistbill`. There are no calendars or floor files on the FTP.
- **Best source:** still the FTP `history_periodic.xml` (about hourly) plus per-bill XML, at 1–2 requests per poll.
- **5 min reachable? No.** Bounded by the source's hourly batches and by robots on `/tlodocs/` and `/BillLookup/`. A written OK from TLC for the S6 floor-action pages (and a House equivalent) would give minutes for Senate floor actions.

### FL Florida — survey: about 1 h → about 1 h; targeted 15–25 min
- **Re-checked:**
  - The flsenate bill list form has no sort-by-last-action or date filter. Its fields are SessionYear, Chamber, BillNumber, BillRange, SearchQuery, Citation, FiledBy and BillType.
  - The bill page shows dated history only, with no XHR feed.
  - `leg.state.fl.us/data/session/2026/citator/Daily/` returns 403 as a directory, but the named PDFs are linked publicly.
- **robots:**
  - flsenate.gov: `Crawl-delay: 10` (from the survey).
  - flhouse.gov: `User-agent: *` disallows `/Sections/Bills/bills.aspx`, `/api`, `/LD`, `/Sections/Documents/loaddoc.aspx` and others, with **no Crawl-delay**.
  - leg.state.fl.us: disallows only `/employees/`.
- **Lead (unverified):** House per-bill detail pages (`/Sections/Bills/billsdetail.aspx?BillId=`) are not disallowed and have no crawl delay. If they carry both chambers' history, polling the 50–150 calendared bills at 1 request per second takes 1–3 min. I could not confirm the URL or its content.
- **Best now:** take the day's calendared bills from the Senate daily calendars and committee agendas, then poll flsenate bill pages at 10 s each: 100 bills is about 17 min. Use the citator PDFs (3 times a day, unverified) as a backstop.
- **5 min reachable? Not on the Senate host.** Bounded by our rate limit (the 10 s crawl delay). It might be reachable through flhouse.gov bill pages (unverified).

### PA Pennsylvania — survey: actions 1 h, votes 5 min → confirmed; floor summary at adjournment
- **New:** the House RSS `/house/rss/session/reports` carries a "Daily Session Update" by the Parliamentarian. It covers referrals, bills reported, second and third consideration, and resolutions adopted.
  - For 11/10/2026, the session adjourned at 6:23 PM and the RSS item is stamped 6:27 PM ET. So it posts at adjournment.
  - The 11/19 item is stamped 12:15 PM, so it may also post mid-day (unverified).
- The Senate `/senate/rss/session/notes` items are PDF summaries posted 0–2 days later (Jan 7, 2025 session, posted Jan 9).
- Full RSS list (verified): calendar, calendar-tabled, amendments, journals, members, reports, votes, committee schedule and assignments, memos; Senate also notes and executive nominations.
- **robots:** palegis.us has only a UserWay group, so everything is allowed for us.
- **Best source:** votes RSS (minutes) + House session-update RSS (at adjournment) + hourly Bill History XML. Cost is 4–6 requests per poll.
- **New freshness:**
  - Floor votes: 5 min.
  - Other House floor actions: end of session day, or 1 h.
  - Committee actions: 1 h.
- **5 min reachable? Only for votes.** Bounded by the source: the bill-history export is hourly on weekdays. Per-bill pages might update live (unverified); polling the calendared bills would then reach 5 min.

### VA Virginia — survey: 1 h, or 15 min with the key → **seconds, keyless push**
- **Source:** SignalR hub `https://lis.virginia.gov/LegislationEvent/events`, message `ReceiveEvent` (an array of LegislationEvent rows carrying `LegislationID` and `LegislationEventID`).
  - Production `API_SERVER` is `https://lis.virginia.gov` (from `/envconfig.js`).
  - Anonymous negotiate returned 200 with WebSockets, SSE and LongPolling.
  - Floor current item: hub `/Calendar/currentitem`, invoked with `GetCalendarCurrentItem(CalendarID)`.
  - Minutes hubs (`/MinuteEntries/entries`, `/MinutesBook/categories`) exist too. Their write methods (`SaveEntry`, `SaveCategory`) need a staff token. We only listen, never invoke them.
- **Backfill and repair:** the keyless `GET /LegislationEvent/api/GetPublicLegislationEventHistoryListAsync` (parameters not worked out), plus the hourly CSVs.
  - `BILLS.CSV` 20271 still showed `Last-Modified` 00:00 GMT, so it is daily out of session.
- **robots:** lis.virginia.gov serves SPA HTML for `/robots.txt`, so there is no robots file.
- **Cost:** 1 negotiate plus 1 long-lived WebSocket. Zero polling, so the 1 request per second limit doesn't apply. Reconnect with backoff. Gap-fill after each reconnect from the CSVs or the public history API.
- **Caveats:**
  - It is undocumented and internal to the SPA.
  - Whether it broadcasts all bills (rather than per-group) is inferred from the client-side filter (unverified until the January 2027 session).
  - Tell DLAS we hold one connection open, the way a browser tab would.
  - It is official, free and keyless, so it fits decision 0092 for bill sources.
- **5 min reachable? Yes**, likely seconds. The source posts as clerks enter events.

### NJ New Jersey — survey: 1 h → confirmed 1 h
- **Verified cadence:** `DB2026.zip` `Last-Modified` went 01:02 → 02:02:23 GMT (174,834,394 bytes, has an ETag), so it is hourly.
- **Candidates:**
  - **Legislative Digest JSON** (`/api/legislativePub/legislativeDigest`, keyless): the 11/23 digest was published 11/24 at 12:00 PM, so next day.
  - **Bill subscription:** the bill page JS POSTs `{bill, email}` to `/api/billSubscriptions/addSubscription`, with no login seen. That is a possible inbound-email push; delivery speed (unverified).
  - **Pages:** `/live-proceedings` is video. `/session-schedules` is a schedule.
- **robots:** `User-agent: *` `Allow: /`.
- **Best source:** HEAD on the DB zip every 5 min (1 request), then 1 GET of 175 MB only when it changes. Add the vote zips. Test the email subscription in session.
- **5 min reachable? No.** Bounded by the source's hourly DB export. The per-bill `billHistory` API might be live (unverified), but there is no change list to drive it beyond calendared bills.

### MD Maryland — survey: 15 min to 1 h → **floor 1–2 min; committee and other 1 h**
- **Source:**
  - Change check: `POST https://mgaleg.maryland.gov/mgawebsite/FloorActions/CheckProceedingsChanged` with JSON `{"id":"house"|"senate","viewPage":"FollowBothChambers"}`.
  - On change: `GET /mgawebsite/FloorActions/GetProceedings/{chamber}?viewPage=FollowBothChambers`.
  - Out of session, GetProceedings returned 500 because there are no 2027 proceedings yet.
  - Other floor pages: `/FloorActions/Index/{chamber}`, `/FloorActions/Status`, `/FloorActions/Agenda/agendas`.
- **Master list:** hourly (download-box note, and `Last-Modified` 00:35 → 01:40 GMT).
- **robots:** none (404 on both hosts).
- **Cost:** 2 small POSTs per poll, plus 1 GET per changed chamber. A 1-minute poll is 2–4 requests a minute.
- **Caveat:** the format and bill-level detail of the proceedings are (unverified) until January. Votes stay PDF.
- **5 min reachable? Yes for floor actions** (the source refreshes live; the page itself polls every 15 s). Committee actions are bounded by the hourly master list.

### MA Massachusetts — survey: 30–60 min → about 5 min for calendared and agenda bills
- **Verified Swagger paths:**
  - No change list.
  - `/Sessions/{id}` returns only time and place, not the agenda.
  - `/Hearings/{eventId}` exists (its agenda contents are unverified).
  - The House and Senate calendars are HTML at `/ClerksOffice/{House|Senate}/Calendar` (linked from the home page; robots allows everything).
- **Plan:** each session day, take the bills on the calendar and hearing agendas (usually under 150) plus bills with new roll calls, and poll `DocumentHistoryActions` every 5 min. That is about 2.5 min at 1 request per second. Keep the tiered crawl for the rest.
- **5 min reachable? Yes for targeted bills**, if the clerks post history the same hour (actions carry clock times; lag unverified). Other bills are bounded by our rate limit at 30–60 min.

### WI Wisconsin — survey: 45–60 min (votes 5 min) → floor about 5 min for calendared bills
- **Re-checked:**
  - robots still has `Disallow: /feed/` and `/doc/feed/`.
  - `/document/calendar/2025/top`, `/document/sessioncalendar/...`, `/document/hearingschedule/...`, `/document/votes/...` and `/document/journals/...` are allowed.
  - Notify (`notify.legis.wisconsin.gov`) sends "nightly personalized emails" (search result; unverified), so it is too slow.
- **Plan:** poll the proposal history pages of calendared bills (floor calendar) and hearing-schedule bills every 5 min, plus the 2 vote lists.
- **5 min reachable?**
  - Floor actions: yes, if the history page updates as the chief clerks enter them (unverified).
  - Other actions: bounded by our rate limit (no allowed change list) at 45–60 min.
  - Asking LTSB to allow `/feed/custom/allfloor` for our UA would remove the bound.

### CO Colorado — survey: 15 min → 5 min
- **Re-checked:**
  - robots also disallows `/cable/`, Rails ActionCable, which is the site's websocket. So a push channel likely exists but is off limits; ask before using it.
  - The bill page has no `turbo-cable-stream-source` or action-cable meta tag, so it doesn't subscribe publicly.
  - History is dated only. Vote pages carry exact timestamps (survey).
- **Best source:** bill search sorted by "Last Action Descending", 1–2 requests per poll, so polling every 5 min costs nothing. Then about 3 requests per changed bill.
- **5 min reachable? Yes** by request budget. The real bound is the source's posting lag (unverified). The survey's 15 min was a choice, not a limit.

### OH Ohio — survey: actions 30–45 min → 5 min for calendared and agenda bills
- **Verified:**
  - The SOLAR API index includes `house_calendars`, `senate_calendars`, `pending_{house,senate}_committee_meetings/<date>` and `cmtedays`.
  - `/calendars/house/` returned 36 calendars with `revno` and date. The latest is `house_calendar_11182026_02`.
  - Responses send `Cache-Control: max-age=60`.
- **Plan:** each poll, fetch both calendars, the pending meetings and the legislation list (diffed on `revno`). Then fetch `/legislation/<bill>/actions/` for every bill on today's calendars and agendas: 20–100 requests, 1–2 min.
- **5 min reachable? Yes** for those bills. The source's posting lag is (unverified); actions carry exact `occurred` times. Others stay on the 45 min rotation, bounded by our rate limit.

### MN Minnesota — survey: same day → confirmed same day
- **Verified:**
  - Revisor bill XML gives `ACTION_DATE` with no time (`2025-02-17 00:00:00`).
  - Only text versions carry `DATE_INSERT` times.
  - Responses are cache-fronted (`x-cache-bucket: short`, `x-cache-status: HIT`).
  - robots is unchanged (the `status_results.php` versus `status_result.php` question is still open).
- No live floor page found. The search found only Session Daily news stories.
- **Best:** journal-driven polling, plus the existing vote adapter. House vote pages may post within minutes (unverified).
- **5 min reachable? No** for actions. Bounded by the source: the Revisor's status is date-only and tied to the journals.

### MO Missouri — survey: Senate 15 min, House 1 h → Senate 5 min; House 1 h
- **Senate:**
  - `www.senate.mo.gov/BillTracking/Actions/DailyActions?selectedId=YYYYMMDD&year=&session=R` (217 KB) lists every bill acted on that day, including House actions on Senate bills.
  - For 5/14/2026: 39 bills, for example "Bill Placed on H Informal Calendar".
  - robots disallows only `/Trade/` and `/DistrictWebApps/`.
  - Cost: 1 request per poll, then 1 per bill.
- **House:**
  - `documents.house.mo.gov` has `Crawl-delay: 20`, and its docs ask for no more than one poll every half hour.
  - `house.mo.gov` disallows `/*?` with a 120 s delay.
  - The XML is regenerated hourly.
- **5 min reachable?**
  - Senate: yes (posting lag unverified).
  - House: no. Bounded by both the source (hourly regeneration) and the host's rate rule.

### IN Indiana — survey: 15 min to 1 h → unchanged, open
- `iga.in.gov/robots.txt` returns SPA HTML. The SPA bundle `/static/js/main.e3dfaa6d.js` came back as the 691-byte HTML shell to our UA, so I couldn't read which API host the site calls. I did not retry with other headers.
- The `api.iga.in.gov` docs were not readable, and I did not use the key. No date filter was confirmed (search found nothing).
- **5 min reachable?** Unknown. If the keyed API has no change list, our rate limit bounds it (about 70 min per full pass). Polling only calendared bills would cut that to about 5 min. Next step: read `docs.api.iga.in.gov` with the key in a browser.

## Summary table

| State | Survey | New estimate | Best source | 5 min? | Bound |
| --- | --- | --- | --- | --- | --- |
| CA | Daily | Daily | downloads.leginfo nightly zip | No | Source (nightly export; leginfo Cloudflare wall) |
| TX | 1 h, votes next day | 1 h | FTP `history_periodic.xml` | No | Source cadence, plus robots on `/tlodocs/` floor-action pages |
| FL | ~1 h | ~1 h; 15–25 min targeted | flsenate bill pages for calendared bills | No (maybe via flhouse.gov, unverified) | Our rate limit (Crawl-delay 10) |
| PA | Actions 1 h | Votes 5 min; floor at adjournment; rest 1 h | votes RSS + House session-update RSS + hourly XML | Votes only | Source (hourly export) |
| VA | 1 h / 15 min key | **Seconds** | Keyless SignalR `lis.virginia.gov/LegislationEvent/events` | **Yes** | None found (broadcast scope unverified) |
| NJ | 1 h | 1 h (email push untested) | DB zip HEAD, hourly (verified) | No | Source (hourly export) |
| MD | 15 min–1 h | **Floor 1–2 min**; others 1 h | `FloorActions/CheckProceedingsChanged` + `GetProceedings` | **Yes, floor** | Source for committee (hourly JSON) |
| MA | 30–60 min | ~5 min targeted; 30–60 rest | API `DocumentHistoryActions` for calendared and agenda bills | Yes, targeted | Our rate limit (no change list) |
| WI | 45–60 min | ~5 min floor (calendared); 45–60 rest | proposal pages from the floor calendar + vote lists | Yes, floor | robots `/feed/` + our rate limit |
| CO | 15 min | 5 min | last-action sorted search | Yes | Source lag (unverified); `/cable/` disallowed |
| OH | 30–45 min | 5 min targeted | SOLAR calendars + meetings → `/actions/` | Yes, targeted | Our rate limit for the rest |
| MN | Same day | Same day | Revisor XML via journals; House votes | No | Source (date-only, journal-driven) |
| MO | House 1 h | Senate 5 min; House 1 h | Senate DailyActions; House XML | Senate only | House host rule + hourly regeneration |
| IN | 15 min–1 h | Unchanged (open) | `api.iga.in.gov` (key) | Unknown | Docs unreadable; no change list confirmed |

## Questions to send
- VA DLAS: may a tracker hold one SignalR connection to `/LegislationEvent/events`? Does it broadcast every bill?
- TLC (TX): permission for the `/tlodocs/<sess>/calendars/html/S6*.htm` floor-action pages (and the House equivalent) at a low rate.
- LTSB (WI): permission for `/feed/custom/allfloor`.
- CO Legislative Council: is `/cable/` a public stream we may subscribe to?
- CA Leg Counsel: bot access to leginfo, or an intraday pubinfo export.
