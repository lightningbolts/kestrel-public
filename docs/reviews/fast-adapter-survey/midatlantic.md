# Fast-adapter source survey: Mid-Atlantic (VA, WV, MD, DE, PA, NJ, NY, DC, PR)

Checked 2026-11-26 (evening PT) with curl (UA `Kestrel/0.1 (+survey)`) and WebFetch/WebSearch.
"(unverified)" marks facts from memory or search snippets that I did not see in a fetch.

## VA Virginia

1. **Sources**
   - Bulk CSV (keyless, official, Azure blob): `https://lis.blob.core.windows.net/lisfiles/{session}/{FILE}`, session code like `20261` (2026 regular), `20271` (2027, already holds prefiled bills). Files seen: `BILLS.CSV` (1.3 MB, last action per chamber, `Last_actid`, text doc ids), `VOTE.CSV` (3.9 MB, one row per vote id followed by member-code/Y/N/X pairs), `Summaries.csv`, `Amendments.csv`, `HISTORY.CSV` (4.7 MB). File names are case-sensitive.
   - The help center says the CSVs refresh hourly during session and `History.csv` nightly. Seen today: BILLS/VOTE/Summaries/Amendments `Last-Modified: Fri, 27 Nov 2026 00:00 GMT` (so hourly or daily regeneration continues out of session), but `HISTORY.CSV` for both 20261 and 20271 last changed 2026-07-29/30. It may be stale or only regenerated in session. Re-check in January.
   - Web API (legislature key): register at `https://lis.virginia.gov/apiregistration`, key sent as `WebAPIKey` header, "more than 40 APIs"; search snippet says partner API is validated for 2025+ session data only. Partner endpoints seen in the site's JS: `/Legislation/api/GetPartnerLegislationByIdAsync`, `/AdvancedLegislationSearch/api/GetPartnerLegislationListAsync`, `/Vote/api/GetPartnerVoteListAsync`, `/Vote/api/GetPartnerVoteByIdAsync`, `/LegislationText/api/GetPartnerLegislationTextByIDAsync`, `/Calendar/api/GetDocketPartnerListAsync`, `/Schedule/api/GetPartnerScheduleListAsync`. No "changed since" endpoint seen by name. `GetPartnerVoteListAsync` without a key returns 401.
   - Keyless public endpoints the SPA calls (e.g. `/LegislationEvent/api/GetPublicLegislationEventHistoryListAsync`) answer without a key but I did not work out the parameters. Prefer the key or CSVs.
   - Per-bill pages: `lis.virginia.gov/bill-details/{session}/{bill}` are a JS SPA, so use the API or CSV instead. Legacy `legacylis.virginia.gov` holds pre-2024 data.
2. **Posting speed**: CSVs hourly in session (docs; Last-Modified on the hour is consistent with that). The API is the live LIS back end, so it is probably same-minute (unverified).
3. **robots.txt**: `lis.virginia.gov/robots.txt` returns the SPA HTML (no robots file), so nothing is disallowed. `legacylis.virginia.gov`: `User-agent: *` with no Disallow ("You may robot now"). The blob host has no robots.txt (400). Allowed.
4. **Cost**: A quiet poll is one HEAD per file (about 4 requests) to compare ETag/Last-Modified, about 4 s. On change, GET BILLS + VOTE (about 5 MB, 2 requests) and diff `Last_actid` per bill. 100 changed bills cost about 6 s with CSV only, or about 200 s with per-bill API detail (2 requests per bill). About 3,000-3,500 bills per session.
5. **Freshness**: about 1 h (CSV), or 5-15 min with the key-based API.
6. **Ease 4**: official keyless bulk CSV with cheap HEAD change checks plus a key API. The CSV only carries last action per chamber, and full history is in a possibly-stale HISTORY.CSV.
7. **Session**: annual, part-time. 60 days in even years and 30 (to 46) in odd years, starting the 2nd Wednesday of January, with a reconvened session in April.
8. **Notes**: The 2027 session (20271) is already live in the blob. The VOTE.CSV layout is positional (vote id, then member code and vote pairs). It needs mapping via a member file (members CSV, unverified). The API key fits decision 0045 (legislature-issued free key).

## WV West Virginia

1. **Sources** (all unverified; the site was unreachable in this run)
   - Bill status pages under `https://www.wvlegislature.gov/Bill_Status/`: `Bills_all_bills.cfm` (all bills, with last action), `Bill_intro.cfm`, `floor_activity.cfm` (daily floor activity), and `bills_history.cfm?input=NNNN&year=YYYY&sessiontype=RS&btype=bill` per bill.
   - Roll-call votes are PDFs (House and Senate) linked from bill history pages (unverified).
   - Daily journals are on the Bulletin Board (`/Bulletin_Board/`).
   - No API, RSS, or bulk file known.
2. **Posting speed**: Bill status is reported same day (unverified). Vote PDFs are posted same day to next day (unverified).
3. **robots.txt**: COULD NOT FETCH. `www.wvlegislature.gov` (129.71.164.30) and `home.wvlegislature.gov` (129.71.164.52) both time out or refuse on 443 from my Mac, from WebFetch, and from the archbox, so this looks like a site outage (Thanksgiving) rather than a block. Re-check before building.
4. **Cost**: Change discovery is about 2 requests (`Bills_all_bills.cfm` House and Senate, compare last-action columns), then 1-2 requests per changed bill plus PDFs. Quiet poll about 2 s; 100 changed bills about 200-300 s. About 2,000-2,500 bills per session (unverified).
5. **Freshness**: about 15 min in session (HTML list diff), if the all-bills page carries last-action dates.
6. **Ease 2**: ColdFusion HTML scraping and PDF votes; no feed or API.
7. **Session**: annual, part-time. 60 days, from the 2nd Wednesday of January to mid-March (February to April in gubernatorial inauguration years).
8. **Notes**: Host down at survey time. PDF-only roll calls (unverified).

## MD Maryland

1. **Sources**
   - Bulk JSON (keyless, official): `https://mgaleg.maryland.gov/{YYYY}RS/misc/billsmasterlist/legislation.json`. The 2026RS file is 8.2 MB (`Last-Modified: 13 Nov 2026`). The 2027RS file exists (`[]`, `Last-Modified: 27 Nov 2026 00:35 GMT`), so it is regenerated on a schedule. Fields per bill: BillNumber, CrossfileBillNumber, sponsors, Status, committees, first/second/third reading dates and actions per house, hearing date-times, chapter, subjects, statutes, `BillVersion`, and **`StatusCurrentAsOf`** (a usable per-bill change marker). There is no CSV twin (404).
   - Per-bill page: `/mgawebsite/Legislation/Details/hb0001?ys=2026RS` (HTML, 129 KB) links to bill text, fiscal notes, amendments, and votes.
   - Votes are PDFs: floor at `/{YYYY}RS/votes/house/NNNN.pdf` (and `/senate/`), committee at `/{YYYY}RS/votes_comm/hb0001_ent.pdf`.
   - No API or RSS found.
2. **Posting speed**: JSON refresh cadence unknown, but the 2027 file was rewritten minutes before the check, so probably hourly or better. Vote PDFs are posted same day (unverified).
3. **robots.txt**: `mgaleg.maryland.gov/robots.txt` and `www.` both return 404, so there are no rules and everything is allowed.
4. **Cost**: 1 request (8 MB JSON) per poll; diff `StatusCurrentAsOf`. Each changed bill needs 1 detail page plus about 1-3 vote PDFs. Quiet poll about 1 s (or use a HEAD/ETag first). 100 changed bills cost about 200-400 s if votes are needed. About 3,000 bills per session.
5. **Freshness**: 15 min to 1 h for status. Votes need PDF parsing.
6. **Ease 4**: official JSON master list with a per-bill as-of stamp. Votes are PDF only.
7. **Session**: annual, part-time. 90 days, 2nd Wednesday of January to early April.
8. **Notes**: The JSON holds milestone fields, not a full action list, so derive events from field changes or scrape the detail page for full history. Roll calls need a PDF parser.

## DE Delaware

1. **Sources**
   - RSS (official, keyless): `https://legis.delaware.gov/RSSFeeds/{IntroducedLegislation|CommitteeLegislation|OutofCommitteeLegislation|InLieuLegislation|StrickenLegislation|HousePassedLegislation|SenatePassedLegislation|GovernorSignedLegislation}`. They are empty now (`lastBuildDate Thu, 26 Nov 2026 20:27:54 -0500`, regenerated live) because the 153rd GA ended and the 154th starts in January 2027. The page warns the feed links change with each General Assembly.
   - Daily Activity Reports: `https://legis.delaware.gov/Daily` (Kendo grid) and `/DailyRecords`; ready lists at `/Chambers/{House|Senate}/ReadyList`; roll calls at `/Chambers/{House|Senate}/RollCall`; agendas at `/Events/Agenda/{House|Senate}`.
   - The Kendo grids load JSON from `/json/...` POST endpoints (e.g. `/json/AllLegislation/GetAllLegislation`, `/json/BillDetail/GetVotingReportsByLegislationId`) (unverified; this is how the Open States DE scraper works).
   - Per-bill page: `/BillDetail/{LegislationId}`. Roll-call detail is HTML.
2. **Posting speed**: The RSS regenerates on request, so it is near real time. Roll calls are posted same day (unverified).
3. **robots.txt**: none (`/robots.txt` redirects to the 404 page), so everything is allowed.
4. **Cost**: 8 RSS requests per poll (or 1-2 daily-activity JSON calls), about 8 s quiet. Each changed bill needs about 2-3 requests (detail plus votes JSON), so 100 changed bills cost about 250-300 s. About 1,500 bills per GA.
5. **Freshness**: about 5-15 min.
6. **Ease 3**: RSS change signals plus a JSON back end, but undocumented, and feed URLs change each GA.
7. **Session**: two-year GA with annual sessions, part-time. 2nd Tuesday of January to June 30.
8. **Notes**: No session activity until January 2027, so fixtures must wait or come from the 153rd GA's per-bill pages.

## PA Pennsylvania

1. **Sources** (all at `https://www.palegis.us/data`)
   - Bill History bulk XML ZIP: `/data/file?documentType=BillHistoryData&session=2025_0` (current session). The page says "The XML file is now updated hourly, Monday through Friday!" and the file includes the date each bill was updated plus links to text per printer's number, co-sponsor memos, and amendments.
   - RSS per chamber (the page says they are "refreshed whenever new data is published"): `/{house|senate}/rss/session/votes`, `/session/calendar`, `/session/amendments`, `/session/journals`, `/session/reports`, `/committee/schedule`, `/committee/assignments`, `/legislation/memos`, plus Senate `/session/notes` and `/session/executive-nominations`.
   - Votes RSS items link to `/house/roll-calls/summary?sessYr=2025&sessInd=0&rcNum=1625` with counts in the description. Senate roll calls are similar.
   - Per-bill page: `/legislation/bills/2025/hb1234` (HTML) (unverified path shape).
2. **Posting speed**: Roll calls are posted within minutes. The House RSS item for HR 654 has pubDate `10 Nov 2026 17:07:39 GMT` on the vote day, and Senate items are stamped `17 Nov 2026 18:33-19:11 GMT`. Bill history XML is hourly on weekdays.
3. **robots.txt**: `www.palegis.us` has only a group for the UserWay scanner UA (`Disallow: /legislation/bills/*`, `/cfdocs/`) and **no `User-agent: *` group**, so everything is allowed for Kestrel. The legacy `www.legis.state.pa.us` has `User-agent: *`, Disallow `/search/ /scripts/ /Batch/ /cfdocs/Errors/ ...`, and `Crawl-delay: 5`, so avoid the legacy host or honor 5 s there.
4. **Cost**: Votes and calendar RSS are 2-4 requests, plus hourly 1 ZIP request (size unknown, probably a few MB). Each roll call needs about 1 request. Quiet poll about 4 s; 100 changed bills cost about 1 ZIP plus 100 roll-call requests, about 105 s. About 5,000+ bills per session.
5. **Freshness**: votes about 5 min (RSS); actions about 1 h (XML, weekdays).
6. **Ease 5**: official bulk XML with per-bill updated dates plus live RSS for votes and calendars.
7. **Session**: two-year session (2025-2026; the 2027-2028 session starts January 2027), full-time, year-round.
8. **Notes**: The session code `2025_0` will become `2027_0`. The Monday-Friday-only XML means weekend actions are late, but PA rarely sits on weekends. Roll-call summary pages are HTML.

## NJ New Jersey

1. **Sources**
   - Already built: vote adapter `services/ingest/.../adapters/nj_njleg` polls `pub.njleg.state.nj.us/votes/` zips (e.g. `A2026.zip`, last changed `11/26/2026 8:30 AM`, once a day). It does not carry bill actions.
   - Bulk DB (keyless, official): `https://pub.njleg.state.nj.us/leg-databases/2026data/DB2026.zip` (175 MB, `Last-Modified 27 Nov 2026 01:02 GMT`) and `DB2026_TEXT.zip`. `DB2024.zip` was also rewritten at 00:30 GMT, so it refreshes often (at least daily, probably several times a day). It contains the MAINBILL/BILLHIST/sponsor tables (unverified table names).
   - JSON API used by the site (keyless): `https://www.njleg.state.nj.us/api/billDetail/billHistory/{bill}/{year}` and `/api/billDetail/billSponsors/...` return 200 JSON. My sample IDs returned `[]`, so the bill and year format needs work. No "recently updated" route found (404).
   - Sitemaps: `/sitemaps/bills-sitemap.xml` (may carry lastmod).
2. **Posting speed**: The DB zip is rewritten within hours (seen today). Vote zips are daily.
3. **robots.txt**: `www.njleg.state.nj.us`: `User-agent: *` / `Allow: /`. `pub.njleg.state.nj.us/robots.txt` redirects there. Allowed.
4. **Cost**: 1 HEAD per poll on DB2026.zip (1 s); on change, 1 × 175 MB GET. That is bandwidth-heavy but only 1 request. With the JSON API, about 2 requests per changed bill, so 100 bills cost about 200 s. About 10,000+ bills per two-year session.
5. **Freshness**: about 1 h for actions (DB zip diff), daily for votes (existing adapter).
6. **Ease 4**: official bulk DB with a frequent refresh. It is large, and the API is undocumented.
7. **Session**: two-year session (2026-2027), year-round, part-time; heavy in December/January lame duck and June budget.
8. **Notes**: Consider extending the existing NJ adapter to read BILLHIST from DB2026.zip. Use a HEAD/ETag gate to avoid repeat 175 MB downloads.

## NY New York

1. **Sources**
   - NY Senate Open Legislation API v3 (legislature key: free sign-up on the legislation.nysenate.gov home page; without a key it returns `"A valid API key is needed"`, errorCode 701). It covers **both chambers'** bills.
   - Change list: `GET /api/3/bills/updates/{fromDateTime}/{toDateTime}`, params `type=processed|published`, `detail`, `filter` (e.g. STATUS, FULLTEXT, VOTE), `limit` 1-1000, `offset`, `summary`. Docs mark `fullBill` deprecated and removed on 2026-12-01, so fetch each bill instead.
   - Per bill: `GET /api/3/bills/{sessionYear}/{printNo}?view=no_fulltext` returns all amendment versions, actions, and the `votes` block (committee and floor).
   - Docs state "Requests made with an API key are limited to 10 requests per second and 4 concurrent requests per key". Our 1 req/s is well inside.
   - Assembly site `nyassembly.gov/leg/?bn=A01234&...` has Assembly floor and committee votes (HTML). OpenLeg's votes are mainly Senate (unverified).
2. **Posting speed**: OpenLeg ingests LBDC data feeds continuously, so minutes (unverified). `processed` timestamps on the update feed give exact lag once a key is in hand.
3. **robots.txt**: `legislation.nysenate.gov`: `User-agent: *` with no Disallow, so allowed. `nyassembly.gov`/`www.nyassembly.gov`: only `User-agent: GPTBot / Disallow: /`, so allowed for Kestrel.
4. **Cost**: Change discovery is 1 request per 1,000 updates. Each changed bill needs 1 request (plus 1 Assembly page if Assembly votes are needed). Quiet poll about 1 s; 100 changed bills about 101-201 s. About 18,000-20,000 bills per two-year session (high).
5. **Freshness**: about 5 min.
6. **Ease 5**: documented API with a timestamped change feed. The key is legislature-issued and free (decision 0045).
7. **Session**: two-year session (2025-2026; 2027-2028 starts January 2027), January to early June, effectively full-time.
8. **Notes**: Do not use `fullBill=true` (removed 2026-12-01). Store the key as a production GitHub secret per 0045. Assembly roll calls may need a separate HTML adapter.

## DC District of Columbia

1. **Sources**
   - LIMS (`https://lims.dccouncil.gov`): React SPA plus an API (documented at the "brackets API icon" on LIMS; the Council "improved our API access, and made it more secure", so a council-issued key is reported; unverified). Legislation detail, actions, and Council votes all live in LIMS.
   - `dccouncil.gov` (WordPress) has news and hearing notices, not bill data.
   - DC Register (dcregs.dc.gov) publishes enacted acts and notices (not checked).
2. **Posting speed**: unknown; LIMS is updated by the Secretary's office same day (unverified).
3. **robots.txt**: **confirmed blocked.** `lims.dccouncil.gov/robots.txt`:
   ```
   # Group 1
   User-agent: *
   Disallow: /
   Sitemap: https://lims.dccouncil.gov/sitemap.xml
   ```
   The API lives on the same host, so every path we'd need is disallowed. `dccouncil.gov` allows everything (`Disallow:` empty) but has no bill data.
4. **Cost**: n/a until access is resolved. About 1,500-2,000 measures per Council Period.
5. **Freshness**: not achievable under rule 12 today.
6. **Ease 1**: robots disallows the whole LIMS host, API included.
7. **Session**: two-year Council Period (Period 26 runs 2025-2026; Period 27 starts January 2027), full-time, year-round, with a July-August recess.
8. **Notes**: The only path is to ask the Council Secretary for written permission or an API key that explicitly covers automated use. Then the owner decides whether a key grant overrides robots.txt. Do not build without that.

## PR Puerto Rico

1. **Sources**
   - SUTRA (Sistema Único de Trámite Legislativo, run by OSL): `https://sutra.oslpr.org/`, a Next.js site with server-rendered HTML. Measure pages are `/medidas/{id}` with sequential numeric ids (newest seen 163023 = RS0665, filed 11/17/2026). Each page shows cuatrienio, filing date, title, and tabs Eventos (dated actions such as "Radicado", "Primera Lectura", "Referido a Comisión"), Autores, and Documentos.
   - The home page lists recent "Medidas de Interés". There are also `/medidas` search, `/prontuarios/leyes-aprobadas/{id}`, and `/informes`.
   - Documents (bill PDFs, e.g. `rs0665-26.pdf`) live under `/SutraFiles/`, which **robots disallows**.
   - No API, RSS, or bulk file found. Roll calls are not in SUTRA; they appear in chamber journals and actas (unverified).
2. **Posting speed**: Events carry dates only (no time). Same day to days (unknown).
3. **robots.txt**: `User-Agent: * / Allow: / / Disallow: /SutraFiles/* / Disallow: /SutraFilesGen/* / Disallow: /admin / Disallow: /login` (GPTBot and ChatGPT-User fully blocked). Measure pages are allowed; document PDFs are not.
4. **Cost**: No change list. Discover new measures by probing the next ids (about 1-5 requests per poll), but catching actions on old measures needs a re-crawl of open measures at 1 request each. That is about 6,000-8,000 measures per cuatrienio, so about 2 h for a full pass.
5. **Freshness**: new filings about 15 min; actions on existing measures about 2-4 h (rolling re-crawl) or daily.
6. **Ease 2**: HTML scraping with no change feed. Text PDFs are blocked by robots, and there are no structured votes.
7. **Session**: four-year cuatrienio (2025-2028), two ordinary sessions a year (January to June 30, and mid-August to mid-November) (unverified dates), part-time.
8. **Notes**: Spanish-language actions need a mapping table. Bill text is unavailable under robots (`/SutraFiles/`), and votes are absent.

## Summary table

| Code | Best source | Change list? | Actions lag | Votes lag | robots OK? | Freshness | Ease |
| --- | --- | --- | --- | --- | --- | --- | --- |
| VA | LIS blob CSVs (BILLS/VOTE) + LIS partner API (legislature key) | Partial (HEAD/ETag on hourly CSVs; no API "since" seen) | 1 h (CSV) | 1 h (VOTE.CSV) | Yes | 1 h (15 min with API) | 4 |
| WV | wvlegislature.gov Bill_Status HTML + vote PDFs | No (diff all-bills list) | same day (unverified) | same/next day, PDF (unverified) | Unknown (site down) | 15 min (if reachable) | 2 |
| MD | `{YYYY}RS/misc/billsmasterlist/legislation.json` | Yes (`StatusCurrentAsOf` per bill) | under 1 h (probable) | same day, PDF | Yes (no robots) | 15 min-1 h | 4 |
| DE | RSSFeeds/* + Daily Activity JSON | Yes (RSS by stage) | minutes | same day (unverified) | Yes (no robots) | 5-15 min | 3 |
| PA | palegis.us Bill History XML (hourly) + votes RSS | Yes (RSS; XML has updated dates) | 1 h (weekdays) | minutes | Yes (no * group) | 5 min votes / 1 h actions | 5 |
| NJ | DB2026.zip bulk + existing vote zips | Yes (zip Last-Modified, then diff) | hours | daily (existing) | Yes | 1 h | 4 |
| NY | OpenLeg API `/bills/updates` (legislature key) | Yes (timestamped feed) | minutes (unverified) | minutes (Senate); Assembly HTML | Yes | 5 min | 5 |
| DC | LIMS API (council key) | Unknown | unknown | unknown | **No (Disallow: /)** | blocked | 1 |
| PR | SUTRA `/medidas/{id}` HTML | No (sequential ids for new only) | same day to days | none in SUTRA | Yes, except `/SutraFiles/` PDFs | 15 min new / daily actions | 2 |
