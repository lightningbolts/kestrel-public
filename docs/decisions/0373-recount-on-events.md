# 0373: Dashboards and voting records recount on events, not on every run

## Context

Decision 0146 recounts a dashboard, a district map, or a legislature's voting records when a run for its jurisdiction finished since the last count, or is still running. Live adapters now poll every few minutes: on 2026-11-29 there were about 3,000 live runs in 34 legislatures, but only 2 events were recorded. Nearly every legislature was recounted every hour, and a running backfill kept its legislature recounting every hour until it ended. The hourly dashboard job (`python -m kestrel_ml.dashboards`) took 1 to 4.5 hours per pass, ran back to back, and from 01:51 PT ended failed every time: its last pass had 126 statement timeouts, 94 on the party-unity panel, which reads every floor cast of a session (about 830 MB per state, on a disk that other counts were reading at the same time).

## Decision

- A shared rule, `kestrel_ml.changes.changed_since`, says whether a scope may have changed since it was counted:
  - a live run for one of its jurisdictions, finished since then or still running, recorded an event (`core.bill_events.run_id`); a new action, vote, version, sponsor change, or hearing records one (rule 26);
  - a backfill or replay for one of its jurisdictions, or for every jurisdiction (other than `bill-text`), finished since then; these write no events (rule 5), so they count once they end, not while they run.
- Dashboards and maps keep the rest of decision 0146: a new local day recounts every scope (the nightly job of spec section 7), and so does a change in the sources not current.
- The voting-record count gains the same daily recount: a legislature last counted more than a day ago counts again.
- The voting-record count runs one statement per session instead of one per legislature. A party majority is per roll call and each roll call is in one session, so the rows are the same. On 2026-11-29 the New York and Virginia counts, each a single statement, passed the statement timeout on the first production run after K-293.
- `core.bill_events` gets an index on `run_id` (migration `k294_bill_events_run`).

## Consequence

- In session, a legislature's dashboard still refreshes within the hour of an event, as spec section 7 asks. Out of session, or on days with nothing new, each scope counts once a day.
- A change that records no event and comes from a live run (a title rewritten with no new action, a cast linked to a person) shows at the next local day, at most a day late.
- A failed scope is not marked counted, so it is tried again on the next hourly run, as before.
