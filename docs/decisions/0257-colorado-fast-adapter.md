# 0257 The Colorado fast adapter

- Date: 2026-11-26
- Task: K-122
- Builds on: decisions 0149 (section 1 rules, CO row), 0150 (the fast adapter framework), 0151
  (CO at 5 minutes), 0092 (free official sources), 0118 (committee name match)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter
in that order in parallel, one session each, instead of one at a time. K-122 is the Colorado row.

`leg.colorado.gov` is a Rails site with HTML pages only and no API. Its robots.txt allows the bill
search, bill pages and vote pages. It disallows `/cable/` (ActionCable), bill text, amendment,
committee report and session law downloads (`/bill_files/*/download` and the like),
`/summary_attachments`, and the calendar, journal and `ss` pages. The site answers 406 to a
request without `Accept: text/html`. Every response carries a new `csrf-token` and
`authenticity_token`, so its ETag changes on every fetch and it never answers 304.

The pages were read on 2026-11-26, Thanksgiving, out of session, so no posting lag was measured.

## Decision

1. **Package `kestrel_ingest.adapters.co_leg`**, run as `python -m kestrel_ingest.adapters.co_leg.live`
   on the decision 0150 framework, source `co-leg`, primary for Colorado.
2. **The change list is the bill search** for the watched sessions, sorted by "Last Action
   Descending", 25 rows a page. Each row's LAST ACTION (date and text) is the measure's change
   digest. A poll reads pages until a page's last row is older than the last poll's date minus one
   day, at most 12 pages. In session that is usually one request.
3. **Rule 4 without 304s.** The runner stores a search page as raw only when its digest with the
   form tokens stripped (`parse.stable_digest`) differs from the last one, and counts the skip as
   `search_pages_unchanged`.
4. **A changed measure** costs its bill page and every floor and committee vote page it links, all
   stored as one raw object before parsing.
5. **Sessions watched:** every session of the newest year on the search's session filter (a
   regular session and any extraordinary session of that year). The runner adds the year's
   regular session to `core.sessions` itself with its constitutional dates (the second Wednesday
   of January, plus 119 days), so "in session" holds from the first day even before Open States
   writes the session. Lettered sessions (`2025B`) are added as `special` with no dates.
6. **Identity (rule 6).** `HB26-1116` is `HB 1116` in session `2026A`; `SB25B-001` is `SB 1` in
   `2025B`, matching Open States keys so both sources meet on one bill.
7. **Votes.** Count tags map Yes → aye, No → nay, Absent, Excused, Senate Rule 17(c) →
   not_voting, 17(d) → present; vacant seats and "District NN" rows are skipped. A Senate page
   that lists the President twice drops the second row only when the casts are then exactly the
   counts. The floor page prints no result, so the result is computed from the counts and the
   threshold of the motion. Committee voice votes are `record_kind = 'voice'` with no counts.
8. **Versions are listed, never fetched.** Each version's URL is its `/download` link. The text
   worker now checks robots.txt before it fetches a version and fails the job for good on a
   disallowed URL, instead of retrying it.
9. **Freshness target 5 minutes in session** (decision 0151) in `ingest.freshness_targets` and the
   spec section 5 table. The cron line (every 2 minutes, under `flock -n`) is in
   `infra/cron/crontab`, commented out until the owner says to deploy it.
10. **The page shape may change without notice.** The parser checks the markers it reads and stops
    the run with `ShapeChanged` instead of writing bad rows.

## Consequence

- Gaps left to Open States or later work:
  - Hearings are not parsed: the committees tab gives dates but no times.
  - Committees are not written; actions name them by `committee_ref` (decision 0118). Committee
    votes carry no `committee_source_key`.
  - Extraordinary sessions have no dates, so outside the regular session they poll daily.
  - Every vote page of a changed measure is fetched again; a measure late in a session may cost
    20 requests.
- Rate: Open States reports 429s above about 30 requests a minute; we run at 1 a second.
- The Done-when check "an action reaches `core.bill_events` within 5 minutes" needs a live
  session. The 2027 regular session opens on 2027-01-13, so that check waits for it.
