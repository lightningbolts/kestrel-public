# 0911 Lobbying within minutes, and alerts for lobbying on tracked bills

- Date: 2026-12-24
- Task: K-1041
- Amends: decision 0324 (point 5, "No events", and the hourly schedule), decision 0329 ("No events",
  the daily relink), decision 0548 and decision 0522 (point 8, "No events")

## Context

The owner approved this scope on 2026-12-23: check Congress every 10 minutes and Washington at least
hourly, and alert people when a tracked bill gets a new lobbying registration or report, or a new
committee sign-in. Until now LDA.gov was read hourly (decision 0324), the PDC daily (decision 0329),
and no lobbying or sign-in source wrote an event, so no alert could come from one.

What was true on 2026-12-23 and 2026-12-24:

- LDA.gov allows 15 anonymous requests a minute (we use one every 4.2 s). `filings/?filing_dt_posted_after=`
  answers with a `count` and the filings, so one request says whether anything was posted. It includes the
  second it names: asked with the newest stored posting time, it answers with that filing (found on
  production on 2026-12-26, K-1097; before that fix every check did a full run).
- The PDC's "Lobbyist Reporting History" (nuwx-ay5h) says "Updated every 2 minutes", and both it and the
  L-1 registrations (xhn7-64im) changed within a minute of being looked at. `$select=max(:updated_at)`
  answers in one small request (recorded in `tests/fixtures/k1041`). The L-3 employer totals
  (biux-xiwe) change daily.
- The PDC run relinked every report to its bills on every run (55,541 references, 185 s), then the
  rollup followed.
- Sign-ins exist for Arizona (decision 0548) and Texas (decision 0522). Washington's are not available:
  its site forbids crawlers and the records request is open (decision 0113).

## Decision

### Part A: the checks

1. **A probe first, as the minute pollers do** (`fast.live.SourceProbe`, decision 0726). The new module
   `kestrel_ingest.lobby_poll` (`lda`, `pdc`) runs every 10 minutes. It asks LDA.gov for filings posted
   after the newest stored (one request), or the PDC for `max(:updated_at)` of the L-2 reports and the
   L-1 registrations (two). A probe writes no run row, cursor or raw object and stores nothing (rule 4).
   When nothing is newer (for LDA.gov: no filing, or only filings of the newest stored second) and the
   source's last live run ended well, the start ends there and has written
   nothing at all. There is no hourly read beside it: the daily run is the sweep that trusts no probe, and
   neither source has a freshness target that an hourly run row would serve. A failed probe falls through
   to a run, which logs the failure, and the start after a failed run reads too, so the health check sees
   it recover. A source with no cursor is never loaded by the poll: a first load is the daily job's.
2. **One lock per source.** Each cron line keeps its own flock. The source's lock
   (`lobbying.source_lock`, a file lock) is shared by the daily run and the 10-minute check, so two runs
   never read one host at once and LDA.gov's 15 a minute holds across overlapping runs. The daily run
   takes it inside the module, after slot.sh gave it a slot, so its wait in the catch-up queue (up to 23
   hours, decision 0859) never holds the source. The daily run waits for the read in
   progress, without limit, and is never skipped. A check never waits: it skips that start when a read holds the lock, and also when a
   daily run is waiting for it, so checks cannot starve the daily run. Both free the lock before the
   rollup, which reads no source.
3. **The live lane.** The module sits outside `kestrel_ingest.lobbying`, so slot.sh's catch-up pattern
   does not match it: it takes a live-lane slot for the length of one run, `KC_WAIT=120` so it skips
   rather than queue, and no catch-up job holds it up.
4. **Schedules.** LDA's hourly line becomes daily (06:19 UTC: the issue codes, the backfill of a new
   year when the Congress turns, the daily bill-mention pass of decision 0871). The PDC daily line stays
   at 12:33 UTC and reads all three datasets. The checks run at `2-52/10` (LDA) and `5-55/10` (PDC).
   The state files are unchanged.
5. **The PDC relink follows what changed.** A link's evidence is every current report of its
   organization and month, so a run rebuilds only the (organization, month) pairs its report rows
   touched: a row added, changed, relinked, attached to its registration or removed adds its pair, and
   the pair it left. The daily run, a backfill, or any run more than 20 hours after the last full pass
   rebuilds every link: the repair, which also links reports whose bills were stored after them.
   `test_the_scoped_relink_gives_the_full_passes_rows` proves the scoped result equals the full one on
   the same data, for an added report and for an amendment that drops a bill. LDA's links were already
   per affected pair (decision 0871). A check also attaches only the registrations it wrote, and only to
   the reports it wrote (`lobby_reports_registration`); the join over every registration is the daily pass's.
6. **Pages at once.** After a check that wrote rows, the place's rollup runs with `min_hours=0`: the
   digests of decision 0859 recompute only keys whose inputs moved, so a new report reaches the public
   pages without waiting for the next daily pass.

7. **A page is whole.** A page's report rows, its links and its events commit in one transaction. A run
   that stops anywhere loses no alert (the next run reads the page again and records it) and sends none
   twice (the event's key commits with the rows it is owed for).

### Part B: the events

8. **`lobbying.reported`.** A new original filing (an LDA registration or report, a PDC L-2; never an
   amendment) whose organization names a stored bill that no other filing of the same organization named
   in that session: the federal check is any earlier filing by any registrant for a client of that
   organization; Washington's is any other current report of the organization in the biennium. One
   event per bill per day of detection in the bill's own time zone (`lobbying:<day>`). A filing is no act
   of the legislature, so the event has no `occurred_on`: the bell, the feed and the email show when it
   was detected, never an "action" date. An amendment on the same page as its original neither
   suppresses the original's event nor adds one: a filing counts as earlier by when it was posted. The
   same bill number in another legislature is another bill.
9. **`testimony.added`.** On a live run of Arizona's or Texas's sign-ins, organizations newly signed in on
   an item, or signed in with a new position. One event per hearing item per day
   (`testimony:<item>:<day>`), dated on the hearing's day. A row relinked to an organization it already
   named records nothing.
10. **Grouping.** A later run on the same day adds its organizations to that day's event (the payload is
   rewritten; no second event), so the feed, the bell and the alerts page name them all. An instant
   email or Slack message already sent keeps its words. The payload names up to 10 organizations
   (`orgs`), the count of all (`orgCount`), the filing kinds, the position only where the source states
   one (sign-ins: For, Against, Neutral; neither LDA nor the PDC states one), each filing's link, and
   individuals who signed in as counts by position. No lobbyist, registrant contact or witness is named
   (rule 11). Federal events carry LDA.gov's citation and disclaimer in email and Slack (decision 0324).
11. **Rule 5.** Backfills, first loads, the daily repair, relinks of old reports to newly stored bills, a
    first load of a new state, and amendments of known reports write no events; each has a test.
    - LDA.gov: the live read records events only once its history is read (`baseline` in its cursor, set
      when every year of the backfill is done, and kept when a new year opens).
    - Texas: a new session's lists load as a backfill of their own, and the ready sessions stay live
      beside it. A list that waited for its bill, or was not written on a first load, is quiet on its
      first import.
    - Arizona: the first answer ever stored for a bill is history, and is quiet.
    `lobbying.events.record` also refuses a backfill run itself. The events go through
    `pipeline/commit.py` (rule 26), which queues the dispatcher's match and cache-purge jobs.
12. **Alerts.** "New lobbying report" and "Committee sign-ins" join `BILL_EVENT_TYPES`, off by default,
    so bill, list and topic alerts, Slack rules and the assistant's alert tool offer them under the
    existing cadences and plan rules. "Committee sign-ins" carries the note "Arizona and Texas": nothing
    suggests Washington has them. A link from the email, Slack, the bell, the alerts page or the feed
    opens the bill at `#lobbying` or `#who-signed-in`. Written requests read "signed in" as a sign-in and
    "signed", "signed into law" or "signed in March" as enacted.
13. **The evidence for a registration.** An LD-1 states no period and no money, so the Lobbying section,
    which lists reports, had nothing to show for one. The link is stored as `via = 'registration'` in
    `core.lobby_bill_links`, in its event's transaction, with each filing's page and day posted. The bill's
    section lists those organizations under "Registrations", below the reports: the newest 25 and the full
    count, read straight from a partial index rather than from the rollup. Every total and money figure
    still reads `via = 'report'` alone. A page opened from an alert (`?event=`) reads the
    section's rows from the database, past any copy the browser or a cache holds, and no cache keeps that
    read: it adds no R2 write. The daily LDA pass repairs these links and fills them for the
    filings already stored, silently.
    What is new (decision 0932) counts and lists these events by its one rule, and its two tables use the
    same link. They are choices of the alerts on a bill, a list, a topic or Slack. Following an
    organization (decisions 0845 and 0933) answers another question: what that organization files, on any
    bill.
14. **Two revisions.** `k1041_lobbying_events` swaps the check constraints as NOT VALID, which needs the
    exclusive lock for an instant and waits at most 10 s for it. `k1041_validate_events` validates them
    and builds the two indexes in a transaction of its own, so no exclusive lock is held while the
    stored rows are read.
15. **A checkbox row.** The box of the shared `label.check` row lines up with the first line of its words,
    however many lines they take. A one-line row keeps its height.

## Consequence

### How many events

Measured read-only on production on 2026-12-24, as if this had run from 2026-09-24 to 2026-12-24:

| Source | Filings in the quarter | First namings (organization, bill) | Events | Largest day |
| --- | --- | --- | --- | --- |
| LDA.gov | 28,191 (27,010 not amendments) | 6,846 | 4,146 on 58 days, 2,588 bills | 1,674 on 2026-10-20, the Q3 deadline; the largest event names 89 organizations |
| Washington PDC | 6,313 report rows for August to October | 39 | 37 (by month; the day is not stored) | |
| Arizona and Texas sign-ins | no hearing in the quarter (out of session) | | 0 | |

About 4,200 events a quarter beside the 108,431 bill events of every type in the same quarter: 4% more.
A filing deadline gives up to about 1,700 in a day, one per bill.

### The queries

`EXPLAIN (ANALYZE, BUFFERS)` on 2026-12-24 on a local Postgres 17 with synthetic rows at production
counts (911,504 `lobby_reports`, 600,000 of them Washington's; 386,233 `lda_filings`; 615,660
`lda_bill_mentions`; 1,050,000 `lobby_bill_links`; script and plans in `~/kestrel-runs/k1041/`). Buffers
are 8 kB pages.

| Query | Time | Buffers hit / read | Plan |
| --- | --- | --- | --- |
| Poll: the last live run | 0.011 ms | 0 / 1 | `runs_live_health` |
| Poll: the cursor | 0.006 ms | 2 / 0 | `cursors_pkey` |
| PDC first naming, 50 new reports | 14.3 ms | 1,338 / 183 | `lobby_reports_org` per organization |
| PDC scoped relink, the pairs of 50 reports | 57.6 ms | 1,896 / 301 | semi-join on `lobby_reports_org` and the links' key |
| PDC full relink (the daily repair; every run before) | 7,286 ms | 2,803,071 / 292,135, 37,299 temp | sequential scans |
| LDA first naming, a page of 25 new filings | 103.8 ms | 2,245 / 767 | the organization's clients (`lda_clients_org`), their filings (`lda_filings_client_period`) and mentions (primary key) |
| The day's bill and its event to extend | 0.12 ms each | 3 / 2 | primary keys |

The first scoped relink wrote `false or (pair) in (select ...)`, which planned as two sequential scans
(340 ms, 50,008 pages read); the condition is now generated only for the scoped pass, as a semi-join.

### Load per day, compared with now

| | Before | After |
| --- | --- | --- |
| LDA.gov requests | 24 runs x 2 (issue codes and a page) = 48 | 144 starts x 1 + pages of new filings + 1 issue-code read |
| data.wa.gov requests | 1 run: about 3 pages | 144 starts x 2 probes, + about 2 pages per start that found something, + the daily run |
| `ingest.runs` rows | 24 (LDA) + 1 (PDC) | 1 each, + one per start that found something |
| PDC full relink | every run, 185 s in production | once a day; a writing check costs a scoped relink (58 ms locally) |
| Database time of a start with nothing new | (none: no such start) | two index reads, under 0.1 ms |
| Sent by the database, a start with nothing new | (none: no such start) | PDC 478 bytes, LDA 539 bytes; 2 rows each |
| Sent by the database, a check with 20 new reports | not measured | PDC 41,023 bytes, 166 rows; LDA 69,995 bytes, 229 rows |
| Rollups | at most once in 20 hours per place | also after each check that wrote rows, only the moved keys |

The bytes are counted on the wire between the job and a local Postgres
(`test_an_idle_check_writes_nothing_and_reads_a_few_hundred_bytes` and its federal twin, which print them),
without TLS and without the rollup that follows a check that wrote rows. Idle checks come to about 146 kB
a day for both sources. When the PDC rewrites 20 rows without changing them, the check costs 36,926 bytes.

### Limits

- A report whose registration the PDC publishes in a later run gets its organization then, as a relink,
  and records no event.
- While a check's rollup runs, its own cron lock skips the starts that fall in it.
- A report's row shows in the bill's Lobbying section when that rollup ends, so an instant alert opened before
  then finds the section without it. A registration is read from its link, so it is there at once.
- The PDC's bill that is stored after its report is linked at the next daily run, not the next run.
- The PDC states no day for a report in its rows here, so Washington's measure is by month.
- No source states support or opposition for lobbying reports; Colorado does, and its loader is not part
  of this task, so it records no events.
