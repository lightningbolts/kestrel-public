# 0147 A client guest's dashboard counts follow their client's lists

Date: 2026-11-26

Amends decision 0143, item 4 ("Dashboards and the alert text count each position once, under the client it is held for").

## Context

Decision 0143 counts a client as a holder of a bill when the client has a position on it and any live list in the workspace tracks it, even when none of the client's own lists does (`HOLDERS_SQL` in `services/ingest/src/kestrel_ingest/positions.py`). The insights job writes each client's dashboard rows (`app.ws_pipeline`, `app.ws_panels`) from those holders, so the firm's view of Acme counts a bill the firm tracks on an internal list with Support set for Acme. That is right for firm members: they can open the bill.

A client guest reads the same rows for their client, but which bills a guest can open is set by their client's lists (spec section 6; decision 0143, item 5). Row-level security on `app.watchlist_items` hides the internal list's item, so the bills page (`billRows`) and the bill page both refuse the bill. The guest saw a count of 1 that opened an empty list. Devin's review found this on the workspace state map (PR 195), and the pipeline and scoreboard on main had the same gap.

## Decision

1. **A guest counts only bills on their client's lists.** When a client guest opens the dashboard, each precomputed row is cut to the bills that have an item on one of their client's lists, the bills they can open. A row whose bills are all cut is left out. Firm members' counts are unchanged and still follow 0143.
2. **The cut happens when the guest reads the rows**, in `insights()` in `apps/web/lib/data/insights.ts`, using one key lookup on `app.watchlist_items` by workspace and client, under row-level security. The job keeps writing one set of rows per client. Splitting each client's rows into "on the client's lists" and "position only" would need a schema change to both tables, and reading the guest's lists at view time also keeps the counts right between job runs.
3. **The cut works on any panel's row shape**: a row with `bill_id`, or with `bill_ids` and `moved_bill_ids` (`visibleRow`). A new panel that uses these names, such as the state map, is covered without more code. A panel with another shape must apply the cut itself.
4. **No access check changes.** Row-level security, `billRows`, and the bill page are as they were. The guest still never sees the position held on a bill outside their lists.

## Consequence

- A client guest's dashboard can show fewer bills than the firm's view of the same client. The difference is the client's positions on bills that only other lists track.
- The source and as-of time of a guest's panel still come from all of the client's rows, so a panel can cite a newer read than the bills left in it. This is a few minutes at most and was accepted to keep the cut simple.
- Alerts and client reports are not changed. A guest's alerts come from rules on their own lists, and a client report goes to the firm, which can open every bill (0143, item 4).
