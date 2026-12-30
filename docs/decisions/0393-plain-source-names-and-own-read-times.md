# 0393 Plain source names and each panel's own read time

## Context

Production on 2026-11-30 showed raw adapter slugs (`ca-leginfo`, `il-ilga`, `ok-okhouse`, ...)
on `/`, `/bills`, `/dashboards`, and `/people`: `sourceName()` falls back to the slug, and
`ADAPTERS` and `LEGISLATURE_FEEDS` missed about 35 adapters. Panels also cited the wrong read:

- "Makeup of the legislature" took the newest succeeded run of any adapter for the legislature,
  often a bulk text load (`bulk-text-wa`).
- The dashboards table's Source column and the home tile map took the newest of all a row's
  sources, so the daily people run (or the census) beat the bill feeds the figures come from.
- Most "as of" times took `max(finished_at)` of the adapter with no jurisdiction filter, so a
  multi-state adapter (`openstates`) showed whichever state it read last.
- Several panels had no source line at all, or "No source is recorded yet." when empty.

AGENTS.md section 8 says every panel shows its as-of time and its source. Decision 0114 covers
zones and stale sources, not which read a line cites.

## Decision

- `ADAPTERS` names every adapter in `ingest.freshness_targets`, and the vote, text, and lobbying
  feeds a panel can cite, by the official source's own name, in the style of the existing
  entries. `bill-data` (the health check's per-legislature target, decision 0303) is "the
  Legislature's bill feeds". The per-state bulk text loaders (`bulk-text-<state>`) share one name.
  A test fails when an adapter in `schema.sql`'s freshness targets has no name.
- `LEGISLATURE_FEEDS` holds every feed that reads a legislature's bills, actions, or hearings:
  each state fast adapter, `openstates`, `govinfo-billstatus`, and `us-schedules`. Feeds that
  read only roll calls, text, or early action hints stay out. A test fails when a new fast adapter
  with a freshness target is in neither list.
- A line's read time is the newest succeeded run of its adapter in the row's own legislature, or
  a run that names none (`x.jurisdiction_id = <row's legislature> or x.jurisdiction_id is null`),
  in every source query of the web app's public reads and in `ml.home_national()`
  (migration `k320_home_sources`). `people.sourcesFor()` takes the legislatures as an argument.
  A line that spans legislatures takes the newest read among them.
- The makeup chart cites the adapter that wrote most of the chamber's sitting members' records
  (`core.people.last_run_id`), with that adapter's newest read of the legislature.
- A bill figure cites the newest read of a legislature feed among its sources
  (`newestBillRead()`), else the newest of any. The seats views keep citing the makeup panel's
  sources. The home tile map cites each legislature's bill read and names each source once.
- Empty panels cite the legislature's newest feed read (`latestRead()`, as decision 0153's empty
  panels do): the bill page's empty Votes and "How to weigh in" with no hearing, an empty
  `/bills` (the national read when no single legislature is chosen), and `/civic` Deadlines,
  whose cutoffs come from the legislature's feed. The bill page's What it does, Where it stands,
  and Sponsors cite the bill's own source; Bill text adds the versions' own fetch times.
- `/civic` Voting gets no line: its links are entered and checked by hand, each already says
  "Link checked <date>", and no run reads them. A source line would name a feed that did not
  read them. The owner may decide otherwise.

## Consequence

- No slug shows for an adapter with a freshness target; a new adapter needs a name before its
  migration passes the test.
- Oklahoma's as-of no longer moves when Open States reads Texas.
- The stored `ml.dashboard_home` row picks up the scoped times on its next hourly refresh.
