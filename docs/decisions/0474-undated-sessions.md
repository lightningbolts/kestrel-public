# 0474 The day an undated session starts

- Date: 2026-12-03
- Task: K-416. Builds on decisions 0266 (the session a figure describes) and 0275 (bill menus).

## Context

On 2026-12-03 production held these sessions with bills but no `start_date`: Virginia
`2024-2025` (5,816 bills) and `2026-2027` (3,195), Oklahoma `2025-2026` (5,697) and `2023-2024`,
Hawaii `2025-2026` (5,631) and `2023-2024`, New Hampshire `2025-2026` (2,238) and `2023-2024`,
and small ones (Mississippi `20262E`, Indiana `2027`, Maine `133`, Puerto Rico 1985-1992).

`figures.figure_session` (decision 0266) counted only sessions with a `start_date`, so these
states had no dashboard figures and showed as not loaded on the home tile map. The bill menus'
`refresh.CURRENT_SESSION`, which matches the web app's `currentSession`, counted an undated
`YYYY-YYYY` as starting on 1 January of its first year. The two pickers disagreed.

## Decision

One SQL fragment, `kestrel_ml.dashboards.sessions.session_start`, gives the day a session
counts as starting:

1. its `start_date`, when it has one;
2. else 1 January of the year its identifier begins with (`19xx` or `20xx`): `2025-2026` and
   `2025` start 2025-01-01, and `20262E` (a special session of 2026) 2026-01-01;
3. else the day its bills first acted (Maine's `133`). Among undated sessions without a year,
   the one whose bills began acting last is the newest. The task asked for "the session with the
   newest bill activity". The first action is used instead of the latest, because a late action
   on an old session's bill would otherwise make that session newer than its successor.

A session with none of these has no start and is never a figure's session.

`figure_session`, `current_session`, the audit's dry run (`audit.py`), and `CURRENT_SESSION` all
use it in place of `start_date`. Every other part of decision 0266 stands. A session counts once
it has started (start on or before today). The newest start wins, and a regular session beats a
special one on the same day. A special session counts only when its regular session has none of
the same records. A dated session's start is unchanged, so no dated legislature's pick changes.

The expected picks on 2026-12-03 (`services/ml/tests/test_k416_undated_sessions.py`):

| Legislature | Sessions | Figures | Bill menus |
| --- | --- | --- | --- |
| New Hampshire | undated `2025-2026` only | `2025-2026` | `2025-2026` |
| Virginia | dated `2025` regular (2025-01-08), undated `2026-2027` | `2026-2027` (starts 2026-01-01, later) | `2026-2027` |
| Oklahoma | undated `2025-2026`, undated `2027-2028` with prefiled bills | `2025-2026` (2027-2028 has not started) | `2027-2028` |
| Mississippi | dated `2025`, `2026` regular, undated special `20262E` | `2026` | `2026` |
| Maine | dated `131` (2022-12-07), undated `132` first acted 2024-12-04 | `132` | `132` |

So an undated `2026-2027` beats a dated `2025` regular session once 2026 has begun, because its
derived start is later. It would lose to a dated `2026` regular session that starts after
1 January.

## Consequences

- Virginia, Oklahoma, Hawaii and New Hampshire get dashboard and home map figures from the next
  hourly run.
- The bill menus still take the newest numbering session whether or not it has started (as
  Oklahoma's `2027-2028` above), as the web app does for a dated session. That is unchanged.
- The web app's `currentSession` (`apps/web/lib/data/public.ts`) still uses only rules 1 and 2.
  For a legislature whose newest session has neither a date nor a year (Maine `133`), its pick
  can differ from `CURRENT_SESSION`. The bill list then counts its menus live (decision 0275)
  until a follow-up gives the web the third rule.
- A derived 1 January start is not the day the legislature convened. Session pace and the prior
  session comparison (`panels.pace`, `metrics._prior_for`) still use the stored `start_date`, so
  they show nothing, or the whole prior session, for an undated session.
- Follow-up, the root fix: fill `core.sessions.start_date` at ingest (the Open States runner or
  the normalizer, from the legislature's calendar or the session's first action), so no reader
  derives it. ml must not write `core` (AGENTS.md rule 2), so that is not done here.
