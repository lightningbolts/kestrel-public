# 0241 The Montana fast adapter on api.legmt.gov

- Task: K-141
- Date: 2026-11-27
- Builds on: decision 0149 (the MT row, section 1, and the section 3 question to Montana),
  0151 (the survey amendment), 0150 (the fast adapter framework), 0092 (free official vote
  sources), 0118 (matching committees by name)

## Context

The owner approved the decision 0149 build order on 2026-11-26. The owner also chose to build
every fast adapter in parallel, each in its own session and pull request, rather than one at a
time in rank order. K-141 is the Montana row: rank 36, `api.legmt.gov`, 5 to 15 minutes.

Montana's bill site, LAWS (`bills.legmt.gov`), is a JavaScript app behind an F5 bot defence. The
HTML pages answer a script with a challenge. The app reads its data from `api.legmt.gov`, a
JSON API with no key and no published documentation. The endpoints and request bodies here were
read from the app's own script (`/static/js/main.4638256b.js`) and then checked against the API
on 2026-11-26 and 2026-11-27.

- **robots.txt** on `api.legmt.gov` is `User-agent: *` with `Crawl-delay: 10`. Nothing is
  disallowed. `PoliteClient` keeps 10 seconds between requests.
- **Official and free.** The API belongs to the Legislature (the Legislative Services Division
  runs LAWS). It needs no key, so rule 1 allows it, and it counts as official under decision
  0149, section 1, rule 9.
- **Not documented.** The shape may change without notice. Every reader in
  `adapters/mt_legmt/parse.py` checks the fields it uses and raises `ShapeError`. The run then
  fails instead of writing a bad row.

### What the API gives

- **Bill search.** `POST /bills/v1/bills/search?sort=id,asc&limit=<n>&offset=<page>`.
  - `offset` is a page number, not a row offset: `limit=500&offset=500` returns an empty page.
  - A body of `{"sessionIds": [2], "billTypeIds": [1..6]}` returns every introduced bill.
    Drafts (LC numbers) have no bill type and drop out.
  - Each bill carries its whole status history (`draft.billStatuses[]`). Each status has a
    timestamp to the second, the status code, the chamber, the committee id, the result, and
    the floor vote's id.
  - A bill is about 21 to 25 KB. The 2025 session had 1,759 introduced bills, about 34 MB in
    all.
- **Change list.** The same search with `latestBillStatusProgressCategoryEffectivePeriod`
  (`startDate` and `progressCategoryIds`) returns every bill with a status in one of the listed
  progress categories stamped on or after `startDate`. The filter needs categories, so the
  adapter lists all 24 (`/bills/v1/billProgressCategories`).
  - The filter reads each status's own category (`billStatuses[].billProgressCategory`), not
    its code's, and any status matches, not only the latest. Probes on HJ 32 on 2026-11-27
    showed this. A status whose own category is null is invisible to the filter.
  - In the 2025 sweep, 2,120 of the 37,210 statuses that are neither drafting nor fiscal-note
    steps have a null category. 1,885 of them (5.1%) were followed by no categorised status
    within 15 minutes, with a median wait of 44 hours. The most common are:
    - "Transmitted to Senate" (676) and "Transmitted to House" (398);
    - "Returned to House with Amendments" (160) and "Returned to Senate with Amendments" (97);
    - some committee reports (183) and executive actions.
    The fiscal-note steps are null as well.
  - Two other date filters do not help. `latestBillStatusEffectivePeriod` with no status code
    is ignored, or returns HTTP 500 with dates alone. With a status code it matches only a
    bill's latest status, for one code per request.
- **Per bill:**
  - `/bills/v1/votes/findByBillId`: floor roll calls with each member's vote.
  - `/committees/v1/standingCommitteeMeetingBillHearings/findByBillId`: hearings.
  - `/docs/v1/documents/getBillVersions`: needs `legislatureOrdinal`, `sessionOrdinal`,
    `billType` and `billNumber`, and returns 500 without the first.
  - `/bills/v1/executiveActions/findByBillId`: committee votes.
- **Reference lists:**
  - `/legislators/v1/sessions`. Session 2 is 2025 (ordinals `20251`, the 69th Legislature,
    sine die 2025-04-30). Session 3 is 2027, active, starting 2027-01-04. On 2026-11-27 it held
    only drafts.
  - `/legislators/v1/legislators`, `/committees/v1/standingCommittees` and
    `/bills/v1/billTypes`. The types are HB, HR, HJ, SB, SR and SJ, ids 1 to 6.
- **Times.** Montana wall times with no offset, read in America/Denver (rule 7).

## Decision

1. **Package.** `kestrel_ingest.adapters.mt_legmt`, with source `mt-legmt`. It is Montana's
   primary source through `fast/registry.py`, and Open States stays the backstop.
2. **Each start** runs every 5 minutes under `flock -n`, in session at every start and out of
   session once a day (decision 0150):
   1. Reads the session list (1 request) and takes the one active session. It makes the
      session's `core.sessions` row (identifier `2025`, as Open States names it) when none
      exists. It fills in only empty dates, so "in session" follows the Legislature's calendar.
      A special session stops the run with a `ShapeError`, because its Open States identifier
      is not settled.
   2. **Change list.** A live run asks for every bill with a status stamped since the last poll,
      less 3 hours (`LOOKBACK`), 100 bills a page. The lookback covers a status entered late
      under an earlier time. A quiet poll is 2 requests, 20 seconds at the crawl delay.
   3. **Sweep.** Once a day, and on the first run, the runner reads every bill of the session,
      6 pages of 100 per start, and keeps its page number in the cursor so a stopped sweep
      resumes. The sweep is how a status with a null category (above) is seen. Such a status
      waits for the next sweep or the bill's next categorised status, whichever comes first, so
      at most about a day. A full sweep is about 18 pages: 3 minutes of requests over 3 starts,
      and up to 34 MB of raw pages.
   4. **Commit only what changed.** A bill is committed only when its bytes differ from those
      seen last (a 16-hex SHA-256 prefix in the cursor). Each bill's raw part is cut byte for
      byte from its search page, and the page itself is stored raw first (rule 3).
   5. **Detail requests only when needed.** Roll calls, hearings and versions are fetched only
      when the statuses that bring them change:
      - roll calls: a new vote id;
      - hearings: a referral, rereferral, "Hearing" or "Hearing Canceled" status;
      - versions: the bill's version number, or a transmittal to the Governor, a filing with
        the Secretary of State, or a chapter number.
      Otherwise the last stored payload of that URL is read back from the raw store. A
      "Hearing" status is posted when the committee schedules the bill, so the hearing list
      read at that point already holds the meeting.
3. **First run.** With no cursor, the run is a backfill sweep that writes no events (rule 5). It
   lasts until the sweep's last page, and the first live poll then looks back to the sweep's
   start.
4. **Mapping:**
   - **Actions.** Each status becomes one action, in timestamp order.
     - "(LC)" drafting steps are left out.
     - The description is the status name with its chamber mark removed, plus the result as
       LAWS prints it ("3rd Reading--Bill Passed").
     - The Governor's statuses are executive actions. Filing with the Secretary of State and
       the chapter number are "other" actions. Hearings, executive actions, committee reports
       and tabling are committee actions. Everything else is a chamber action.
     - A committee is named by its standing committee's name ("Business and Labor"), which the
       committer matches under decision 0118.
     - An unknown result stops the bill.
   - **Classification:**
     - A passing "Committee Executive Action" is `committee-passage-favorable`, and a failing
       one is `committee-failure`. A passing "Committee Report" is `committee-passage`.
     - "2nd Reading" is `reading-2` only: a bill that fails there dies by a later status.
     - "3rd Reading" is `reading-3` with `passage` or `failure`.
     - A passing third reading of the other chamber's amendments, or of a (free) conference
       committee report, is `concurrence`.
     - "Missed Deadline for ..." is `failure`. In 2025 every such bill then "Died in Process".
     - "Veto Override" is `veto-override-passage` or `veto-override-failure`.
     - The full table is `_FIXED` and `classify()` in `parse.py`.
   - **Floor votes:**
     - `YES` is aye and `NO` is nay. `EXCUSED`, `ABSENT`, `NOT_VOTING` and `PRESENT` keep
       their meaning.
     - `YES_EXCUSED` and `NO_EXCUSED` are counted as the vote cast (aye and nay). This is an
       assumption from the names: no recorded roll call uses them. Confirm it with the first
       live roll call that does.
     - The counts are the casts' own sums, because the API gives no separate tally. In the
       recorded roll calls every member of the chamber is on the roll (100 House, 50 Senate).
     - A veto override vote needs two thirds of the members present. In 2025 the override
       after sine die was a mail poll with no roll call, so only its status is stored.
   - **Committee roll calls** (`executiveActions`, including `YES_BY_PROXY`) are not read in
     this task. Open States fills them as the backstop, and a second writer of committee
     votes would duplicate rows. A later task can add them.
   - **Hearings.** One public hearing item per meeting. A cancelled meeting is `cancelled`, and
     a moved one is `changed`.
   - **Versions.** Only the base files are versions: `HB0135_1` is Introduced, `_2` Second
     Reading, `_3` Third Reading, any higher number is "Version n", and `_X` is Enrolled. A
     file with a `(n)` suffix is another document filed under that version. Each version's URL
     is the API's stable document ticket link.
   - **Sponsors.** The one primary sponsor (`sponsorId`). In the recording, `billCosponsors`
     returned an empty list for HB 135, so it is not read.
5. **Freshness target.** 15 minutes in session, in `ingest.freshness_targets` (migration
   `k141_mt_legmt`, and `schema.sql`) and in spec section 5. The cron line is in
   `infra/cron/crontab`, commented out until the owner turns it on.

## Consequences

- About 5% of statuses (the null-category ones above, chiefly transmittals between the
  chambers and returns with amendments) miss the 15-minute target and arrive within a day
  instead. Every other status meets it through the change list. The owner may choose a shorter
  sweep interval in session (`SWEEP_EVERY`). An hourly sweep would hold these to about an hour,
  at about 18 requests and up to 34 MB of raw pages an hour.

- A status with a progress category reaches `core.bill_events` within one 5-minute start plus
  the run's own length. Each changed bill costs up to 3 detail requests at 10 seconds each, so
  a busy floor day with many changed bills can make one start run longer than 5 minutes. The
  next start then waits on `flock`, and a bill late in the queue can miss the 15-minute target.
  The January 2027 live check must measure this. If it is too slow, two changes would fix it:
  commit statuses first and fetch details after, or read details on a separate start.
- Until the owner's question below is answered, the adapter keeps to robots.txt and the crawl
  delay and nothing more.
- If the API's shape changes, the run fails with a `ShapeError` naming the field, and Open
  States keeps Montana current meanwhile.

## Open questions for the owner

- **Ask the Legislative Services Division about bot use first** (decision 0149, section 3).
  The API is allowed by robots.txt but undocumented. The owner decides whether to ask, and
  the cron line stays off until then.
- **Sweep interval in session.** Daily (the default here) or shorter, per the first
  consequence above.
- **Live check.** The 2027 session starts on 2027-01-04. The freshness check (a status in
  `core.bill_events` within 15 minutes) waits for January, as decision 0149, section 1, rule 7
  says.
