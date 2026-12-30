# 0433 South Dakota polls a new session that has no bills yet

- Date: 2026-12-01
- Task: K-362
- Builds on: decisions 0185 (the South Dakota fast adapter), 0357 (South Dakota incremental)

## Context

Decision 0185 (item 10) reads `/api/Sessions` once a day and polls the session marked
`CurrentSession`. It expected that session to change in January. It changed on 2026-11-30:
session 174 (Year 2027, StartDate 2027-01-12) is now current and 2026 (session 71) is not.
Recorded on 2026-12-01 with the Kestrel User-Agent (3 requests: robots.txt, Sessions, BillStatus):

- `/api/Bills/BillStatus/174` answers HTTP 200 with the 28-byte body `{"Bills":[],"ActionLogs":[]}`.
- A session with bills answers a JSON list of bills, each with its own `ActionLogs`
  (`/api/Bills/BillStatus/71`, about 3.6 MB).

`parse_bill_status` accepted only a list, so every live run from about 2026-11-30 20:10 UTC
failed with `ShapeError: BillStatus: expected a list`, and would have until 2027 bills appeared.

No object form with bills in it has been seen, in this recording or in the K-142 one, and nothing
in the code or the earlier decisions describes one. Its separate top-level `ActionLogs` suggests a
different layout from the list (actions beside the bills, not inside them), so the list parser
cannot be assumed to fit it.

## Decision

1. **The exact empty object is zero bills.** `parse_bill_status` returns no bills for a body equal
   to `{"Bills": [], "ActionLogs": []}`: those two keys, both empty lists. Any other object (a
   missing or extra key, a non-list value, a bill or an action in either list) still raises
   `ShapeError` (decision 0185, item 9), so a populated object form stops the run before it writes
   anything, and the parser is extended from a recording of it.
2. **The session switch stays as built.** When the current session changes, the live runner
   clears the cursor's bills, fetched days, retries and rechecks, and its stored body hash. With an
   empty new session that is right: the run lists zero bills, reads no bill page, commits nothing,
   writes no event and no delivery, and succeeds as a live run with `bills_listed` 0 and
   `new_session` 1. The 2026 bills stay in `core.bills`. The 2027 session row is created with no
   dates (decision 0185), so South Dakota reads as out of session and polls once a day until Open
   States dates it.
3. **A first run on an empty session** is a backfill of zero bills that finishes, so the next run
   is live and the first 2027 bills arrive live and alert as new bills (decision 0185, item 10).

## Consequences

- South Dakota's run log shows success again, with zero bills, until 2027 bills are posted.
- The 2026 session gets no more polls or sweeps from this adapter. In the K-142 recording of
  2026-11-26 its last action is dated 2026-03-30 (veto day), eight months before the switch, so
  the governor's actions on its bills were already read and no final check is needed. A special
  session would be its own session id and its own `CurrentSession` switch.
- If the Legislature ever answers the object form with bills in it, the runs fail with
  `ShapeError` until the parser learns that form from a recording. That is the intended failure
  (decision 0185, item 9).
