# 0258 Arkansas bill actions from the legislature's Recent Activities list

- Date: 2026-11-26
- Task: K-140
- Builds on: decisions 0094 (Arkansas roll calls), 0149 (fast adapter survey, section 1),
  0150 (the shared framework), 0151 (survey amendment), 0014 (source precedence), 0092 (free
  vote and bill sources)

## Context

Arkansas bills reach Kestrel only from the Open States scraper, which re-crawls the state about
every 6 hours. The legislature's own site, `arkleg.state.ar.us`, already feeds the roll call
runner (`adapters/ar_arkleg`, decision 0094). Decision 0149 ranks Arkansas 35th, with a
`/Bills/RecentActivities?date=` change list and the bill page the vote runner reads. Decision
0151 does not change the Arkansas row. On 2026-11-26 the owner approved the decision 0149 order
and chose to build every adapter in parallel, one session per task.

The source was checked on 2026-11-26 (Thanksgiving; Arkansas is out of session until January
2027):

- `robots.txt` is `User-agent: *` / `Allow: /`. It disallows only `ChatGPT-User` and `ChatGPT`.
- `RecentActivities?date=2025-02-12` returned 766 KB with 297 rows, and `?date=2025-04-15`
  returned 1.5 MB with 625 rows. Each row gives the bill link (with its session code), the
  chamber, the action and the time to the second. The page holds every row of the day, with no
  paging: the table's `aria-rowcount` is the row count plus the header. `?date=2026-11-25`
  returned 50 KB and "No bill actions found for this day."
- Neither page sends an ETag or a Last-Modified, so a poll cannot be conditional.
- The Open States scraper (`openstates-scrapers/scrapers/ar/bills.py`) reads its actions from the
  same Bill Status History table. It collapses the cell's spaces, maps the Chamber column to
  lower or upper, and stamps the action with the Central time.

## Decision

1. **A second runner in the same package.** `ar_arkleg/bills.py` parses the two pages, and
   `ar_arkleg/bills_live.py` is the runner, under source `ar-arkleg-bills`. The roll call
   runner (`live.py`, source `ar-arkleg`) stays as it is and keeps Arkansas roll calls through
   `precedence.ROLL_CALL_SOURCE`. The bill runner writes no votes, and the committer never
   removes a vote another source wrote.
2. **Primary source.** `ar-arkleg-bills` is in `fast.registry`, so it is the primary source for
   Arkansas (decision 0014). Open States keeps running as the backstop and fills only the
   fields it lacks.
3. **Change list.** Each run reads the list for today, and for each day since the last poll (at
   most 2 days back), so lines posted late on the previous day are not missed. A bill whose
   lines differ from the last poll's is queued, and its bill page is read (1 request).
   - A page that does not yet show a line its list named stays queued for up to 6 runs.
   - Work stops starting new bills after 240 seconds, so a run fits its 5-minute cron slot.
     Unread bills stay queued.
4. **Backfill.** With no cursor, or when core gains a session of the newest biennium that the
   runner has not read, the runner reads every bill page of those sessions as a backfill. That
   means the bills core holds, plus bills the list named before core had their session. A
   backfill writes no events (rule 5) and saves its progress every 25 bills.
5. **Takeover without a second alert.** The snapshot follows the Open States one for the same
   page:
   - The action text, the chamber and the Central date are the same, so the rule 8 hash is the
     same and the committer re-keys the Open States action rows.
   - Versions use the URLs and keys the Open States loader stores. The bill text is at
     `www.arkleg.state.ar.us/assembly/<year>/<slug>/Bills/<bill>.pdf` (a special session's is
     under `/Bills/FTPDocument`), keyed `HB 1220|`. Each amendment's PDF link is keyed
     `Amendment S1|<date>`, and the act PDF is keyed `Act 102|`.
   - The committer now lets the primary take over a version that another source stored under
     the same URL (`pipeline/commit.py`). The row keeps its id and text and is not announced
     again. This is the same change the Massachusetts branch (K-121) makes, so the two merge.
   - A bill Open States wrote first, which this source has not written yet, is written silently
     the first time, as Massachusetts does. A bill new to core alerts (`bill.introduced`).
6. **Action classes** come from the legislature's own wording: "Filed", "Read the third time and
   passed.", "Returned by the Committee Do Pass", "DELIVERED TO GOVERNOR.", "Notification that
   HB1220 is now Act 102", and so on (`bills.classify`).
   - "Read the third time and failed." is a `failure`. A later "Motion to Expunge the Vote" or
     "Reconsideration Passed" is a `reconsideration`, which undoes the failure.
   - "Died ... at Sine Die adjournment." needs no class (decision 0108).
   - HR, SR, HMR and SMR are simple resolutions.
7. **Shape checks.** A list without its heading, or whose read row count differs from the
   page's own count, raises `PageChanged`, and nothing from that list is used. So does a bill
   page without its heading, Bill Number field or history table.
8. **Freshness: 15 minutes in session**, by migration `k140_ar_bills_freshness`, in
   `schema.sql`, and in spec section 5. Out of session the runner runs once a day
   (`fast.is_due`).
9. **Cron** every 5 minutes under `flock -n`. The line is committed in `infra/cron/crontab` but
   commented out until the owner says so (decision 0149, section 1).
10. **Fixtures** were recorded once on 2026-11-26 with
    `python -m kestrel_ingest.adapters.ar_arkleg.record_bills` and the fixture recording
    User-Agent (decision 0003), at 1 request a second. They are the lists for 2025-02-12 and
    2026-11-25, and the bill pages of HB 1220, SB 16, HB 1464, HR 1041, HB 1560 and SJR 24 of
    2025. The before-and-after pairs are the same recorded page cut at a day.

## Consequences

- A quiet poll costs 1 request (up to 1.5 MB on a busy day). Each changed bill costs 1 more.
  The first backfill reads every bill of the biennium, about 3,000 pages, in under an hour.
- An Arkansas action reaches `core.bill_events` within one poll of being posted: 5 minutes plus
  the bill page reads, inside the 15-minute target. This waits for a live run in session
  (January 2027) to be shown.
- Arkansas roll calls stay with the vote runner, which reads bills with a recent action. Its
  pick now follows this runner's `last_action_on`, so it finds new roll calls sooner.
- **Waiting for a live run:**
  - the 15-minute delivery check in session;
  - one production comparison: the Open States Arkansas actions and versions in core should
    match this runner's keys, with no events on the first live run after the backfill;
  - the cron line, after the owner's word.
