# 0483 Date each panel by the newest check that found it unchanged

- Date: 2026-12-03
- Task: K-425
- Builds on: decision 0153 (empty panels cite the newest read), 0390 (bill pages and the bill list
  read the run time live), 0461 and 0478 (every live adapter is checked every 5 to 15 minutes
  between sessions), 0462 (source lists), 0114 (each legislature's zone)

## Context

The owner wants every "as of" on the site within about 5 minutes where possible. Since decisions
0461 and 0478 every legislature's live adapter is checked every 5 to 15 minutes between sessions
(production, 2026-12-03 16:23Z: 20 successful wa-wslws runs in two hours, the last at 16:22Z).

The home page's source list and every dashboard panel still said "Washington Legislative Web
Services, as of Dec 2, 2026, 4:11 PM PST". A panel's sources are `ml.dashboard_panels.sources`,
which `set_sources` (`services/ml/src/kestrel_ml/dashboards/figures.py`) writes when the hourly
dashboards job counts the panel: each adapter's newest run at that moment. `panels()` in
`apps/web/lib/data/dashboards.ts` never moved a time past `computed_at`. So the shown time lagged
the real checks by one to several hours, although a check that finds no change writes nothing
but its run log (AGENTS.md rule 4), so the stored count is still current as of that check.

## Decision

- **The rule.** On a page that shows a stored count (`ml.dashboard_panels`, and the national row
  built from it), each source that is a legislature bill feed (`LEGISLATURE_FEEDS` in
  `lib/sources.ts`) moves forward to that feed's newest `succeeded` `live` run for the panel's
  own legislature that finished after the panel's `computed_at`, **only if no bill of the
  legislature has `core.bills.changed_at` after `computed_at`**. If any bill changed, the source
  keeps the time the job stored, because the count does not yet include that change. A time
  never moves back (a stored time already later stays), never past the newest successful run,
  and never to a failed, partial, running or backfill run, or to another legislature's run.
- **Which sources move.** Only the bill feeds. Every write a bill feed makes goes through the
  normalizer's bill snapshot, whose `content_hash` covers the bill's actions, sponsors, versions
  and roll calls, so each change moves that bill's `changed_at`. Rosters (`openstates-people`,
  `congress-legislators`), roll call feeds that write apart from the bill (`us-votes`,
  `*-votes`), and static sources (`census-tiger`, `census-population`) have no change mark the
  web can read cheaply (`core.people`, `core.person_roles` and `core.votes` carry no
  `changed_at`), so they keep the time the job stored.
- **The change check is the whole legislature**, not only the feed's own bills: a change by any
  source (Open States and a fast adapter for one state) keeps the count's time. That is the
  cautious reading; between sessions few bills change, and in session the hourly count moves
  the time anyway.
- **Roster changes.** The Washington roster reload (once a day, inside a wa-wslws run) writes
  `core.people` and `core.person_roles` without a change mark the web reads. A seat change between
  a count and the next hourly count can therefore show under a moved wa-wslws time on the makeup
  panel for up to an hour. Accepted: the roster changes a few times a biennium.
- **Where.** In the web read path, `liveReads` in `apps/web/lib/data/public.ts`, one batched query
  per page for every panel and legislature on it (`jsonb_to_recordset` of the asks; none when no
  source is a bill feed): `panels()` (dashboard pages, a figure's page, a district map's panel),
  `legislatures()` (the home page's map caption and the /dashboards table, summary and makeup
  lines), and `layerRows()` (the national district layers). A panel with no sources first gets the
  newest read before its count (decision 0153), which then moves the same way. Bill pages and the
  bill list already read the run time live (decision 0390) and are left alone.
- **Not current.** A line's "Not current" list (`facts.notCurrent`, from the health check at the
  last count) drops a source whose cited time is now later than the last good read the health
  check saw, so a moved time never sits beside "Not current" for the same source.
- **Index.** A new index `core.bills (jurisdiction_id, changed_at)` (`bills_jur_changed`, migration
  `k425_as_of_index`). The run lookup uses `runs_succeeded_finished`.

Measured on a local sample of 448,000 bills in 56 legislatures, 302,400 runs and 560 panels
(local Postgres 17, 224 asks, as the national row makes):

| Read | Without `bills_jur_changed` | With it |
| --- | --- | --- |
| The added query | Seq Scan on bills, 170 ms | Index Only Scan, 2.9 ms |
| Dashboard page (`dashboard()`, 10 panels) | | 3 to 5 ms in total, 1 to 1.5 ms added (7 ms cold) |
| National row (`legislatures()`) | | 5 to 9 ms in total, 2 to 5 ms added |

## Consequence

- Between sessions a panel's bill feed reads as of its newest check, within the 5 to 15 minute
  pace, plus the 60 s edge cache (decision 0473). "Counted" on a panel still says when the job
  counted it.
- In session, or whenever a bill changed after the count, the time stays the count's until the
  next hourly count, as before.
- A new feed added to `LEGISLATURE_FEEDS` moves too; a new source that writes rows outside the
  bill snapshot must not be added there without a change mark.
- The index costs a little on every bill write (two columns per bill).
