# 0266 The session a figure describes, and why a score is blank

- Date: 2026-11-27
- Task: K-173. Builds on decisions 0061 (legislature dashboards), 0116 (unclassified special
  sessions), and 0180 (normalized dashboard figures).

## Context

Each dashboard and map job picked "this session" in its own way, through `current_session`: an
open special session with its own bill numbers came first, then the newest started regular
session. In production that went wrong in three ways:

1. Sessions named an extraordinary session but stored as `regular` (Mississippi's "2026 1st
   Extraordinary Session", Missouri's 2025 extraordinary sessions) won as the newest session, so
   the map scored members on four roll calls, or on none.
2. An open special session (Georgia's `2026_ss`) replaced the biennium that holds the year's
   real work.
3. One session served every chamber and every measure, so a chamber whose newest session had no
   roll calls yet (Maryland) went blank while an older session had them.

A map with no figure for a score also left its states blank and said nothing. A reader could not
tell "nonpartisan" from "not loaded" from "a bug".

## Decision

One rule, `figures.figure_session`, picks the session for every dashboard panel and map score:

- **Vote measures** (party unity, missed votes): the most recent session that has started
  (`start_date` on or before today) and has floor roll calls. A map asks per chamber.
- **Sponsorship and bill measures** (bills sponsored, bipartisan cosponsors, bill counts, pace,
  and the other panels): the most recent started session with bills.
- Only top-level sessions count. A **special session** counts only when its parent regular
  session has none of the same records. The parent is the latest non-special session that
  started on or before it. A session is special when it is stored `special` or its name says
  special, extraordinary, called, or extra session (`FIGURE_SESSION_KIND`). The bill numbering
  test in `kestrel_ingest` (`SPECIAL_NAME`, decision 0116) is unchanged.
- Order: newest start date first, a regular session before a special one on the same date, then
  the identifier.

The map panel's facts carry `sessions` (`votes` and `bills`, each `{id, name}` or null) and
`reasons`. `reasons` maps each score with no figure on the map to the first code in
`maps.REASONS` that holds:

| Code | Meaning |
| --- | --- |
| `no_bills` | No started session has bills |
| `no_roll_calls` | No started session has floor roll calls in this chamber |
| `no_casts` | Roll calls are stored without member votes |
| `casts_unlinked` | Member votes are stored but none is matched to a legislator |
| `casts_not_current` | Matched votes, but none by a current member |
| `nonpartisan` | No current member has a party (Nebraska) |
| `no_major_parties` | Members have parties, but none is a Democrat or a Republican (Puerto Rico) |
| `no_party_majority` | No roll call where a member's party held a majority |
| `sponsors_unlinked` | The session's sponsors are not matched to legislators |
| `no_cosponsored_bills` | No current member is prime sponsor of a bill with a second sponsor |

The map shows each reason in Neon's words: in the district panel in place of the figure, and
under the legend as "chamber: reason" for every map shown. The panel's source line names the
votes and bills sessions. Every dashboard panel's source line names its session first.

`python -m kestrel_ml.dashboards.audit` prints the grid of map × score: `ok`, a reason, or
`missing`. "Before" reads the stored figures; "after" is a dry run of this rule in SQL. It runs
in a read-only transaction.

## Consequence

- A two-day extraordinary session, or an open special session, no longer replaces its regular
  session on any dashboard. A special session with no regular session before it that has records
  still counts.
- Party unity can describe a different session than bill counts on one map. The source line says
  which.
- A blank score always says why. The codes are written by the job and read through panel facts,
  so no migration was needed, and pages still read only precomputed rows (rule 25).
- `current_session` stays for the bill numbering paths that use it.
