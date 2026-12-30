# 0114 Source-line time zones and stale sources

## Context

The 2026-11-25 user test found two faults in the line every panel ends with (AGENTS.md section 8).

- N-03: `SourceLine` takes a zone and falls back to Washington's. Most callers passed none, so a
  committee, member, vote, or hearing page for Congress, Idaho, or any state outside the Pacific
  zone printed Pacific times. Decision 0038 says a time uses the jurisdiction's zone and that
  "panels that span jurisdictions still use the default zone", but it does not say what a page
  that spans legislatures does with a row or a cell about one of them.
- F-26 and N-09: the dashboards table marked a row "Not current" when any adapter for the
  legislature was past its freshness target, while the time beside it was the newest source's.
  Congress read "Not current" with a time from that morning. The state dashboard said "Out of
  date" for the same thing. Technical spec section 7 says a state past its target is marked
  "Not current" "with that time", meaning the time of the source that is behind.

The design spec does not cover either rule.

## Decision

Time zones:

- A line, row, or cell about one legislature prints its times in that legislature's
  `core.jurisdictions.timezone`, even on a page that spans many. Each row of the national
  dashboards table and each state's map panel uses its own legislature's zone.
- A single line that covers rows from more than one legislature (a bill list with no state
  filter, a workspace list with bills from two states, a comparison across states) uses
  Washington's zone, as decision 0038 says, even when those legislatures share a zone (Ohio and
  Pennsylvania). `sharedZone()` in `apps/web/lib/format.ts` takes each row's legislature and zone
  and returns the legislature's zone only when every row is from one legislature;
  `ACROSS_LEGISLATURES_ZONE` names the default. A line's rows are the ones it cites: the members
  shown on a directory page, not the filter, and each workspace insight panel's own bills, not the
  whole pipeline.
- Every `<SourceLine>`, and every component that passes a zone through to one, is called with an
  explicit `timeZone` in `apps/web/app` and `apps/web/components`. A test reads the source files
  and fails on a call without one.

Stale sources:

- A line is "Not current" only for a source it cites: the summary panel's sources for the bills
  views and the state page, and the makeup panel's sources for the Legislators view. A behind
  source the panel does not read, such as the governor's order list on a bill count, marks
  nothing. The national map's totals and dashed outlines follow the same rule, since they read the
  same list. On the map, the seat modes (Legislators and Representation) read the roster's
  freshness, like the Legislators table; the state panel marks its bill figures by the bills'
  sources separately.
- The line names each behind source with its own last successful read, in one phrase used on the
  dashboards table, the map panel, and the state page:
  "Not current: govinfo, last read Nov 25, 2026, 9:05 AM EST; Open States, no successful read on
  record." The wording came from Gemini Neon.
- The web app scopes the list. The dashboard job still writes every adapter behind for the
  legislature in `facts.notCurrent`, so no job or data change is needed.

## Consequence

- A legislature whose only stale adapter feeds no figure now counts as live in the map totals.
- A data type that carries rows for a source line also carries the legislature's zone
  (`timeZone`), read in the same query.
- A new page that spans legislatures must say which of the two rules each line follows; the
  source-scan test makes a missing zone a test failure.
