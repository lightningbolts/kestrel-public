# 0233: The Virginia LIS fast adapter

- Task: K-116
- Date: 2026-11-26
- Builds on: decision 0149 (fast adapter survey, Virginia row), 0150 (the shared framework), 0151,
  0045 (legislature-issued keys), 0014 (source precedence)

## Context

Decision 0149 ranks Virginia among the first fast adapters because its Legislative Information
System (LIS) pushes bill events. The public bill page at `lis.virginia.gov` opens a SignalR hub,
`/LegislationEvent/events`, and receives `ReceiveEvent` messages. Open States reaches Virginia
through the partner API, which needs `VIRGINIA_API_KEY`.

On 2026-11-26 the owner approved the decision 0149 order and chose to build every adapter in
parallel, each in its own task. K-116 is Virginia's.

What was checked live on 2026-11-26, at 1 request a second with the rule 13 User-Agent:

- `lis.virginia.gov/robots.txt` answers with the single page app's HTML, so nothing is
  disallowed. The blob host `lis.blob.core.windows.net` has no robots.txt.
- **The hub.** An anonymous negotiate (POST) answers 200 with a connection token. With long
  polling, the first GET answers an empty 200. After the JSON handshake
  (`{"protocol":"json","version":1}` and 0x1E), the next poll answers `{}` and 0x1E. An idle poll
  is cut by the gateway with a 504 after 90 seconds, and the connection survives: the next poll
  is held again. Server-sent events are buffered by the gateway (no headers in 60 seconds), and
  WebSockets would need a new dependency. DELETE ends a connection (202). No message arrived out
  of session.
- **The public history API**, `/LegislationEvent/api/GetPublicLegislationEventHistoryListAsync`
  with `LegislationId` and `sessionCode`, needs no key. A missing id answers 400 with
  `ResourceNotFound`. Every other LIS API tried (the bill list, the sessions) answers 401 without
  the key.
- **The CSVs** at `lis.blob.core.windows.net/lisfiles/<session code>/` answer 304 to their own
  ETag, so a check costs no body. In November, 2027's BILLS.CSV is current (475 bills); its
  HISTORY.CSV is dated July 30.
- **LegislationIDs** are global and interleave across sessions (2026 bills about 98,550 to
  102,000; 2027 prefiles from about 102,470). A carried-over bill keeps its id. The API words
  some lines by the session code asked for ("continuing to 2027" read as 2026, "continuing to
  2028" read as 2027), so a bill is always read under its own session's code.
- The public API leaves out the "Placed on ... Agenda" lines that HISTORY.CSV has.

## Decision

1. **Strictly keyless.** The adapter uses the hub, the public history API and the blob CSVs. It
   does not use the partner API or the public page's embedded web key. The partner key stays
   Open States' (decision 0045), so a missing key needs no skip here.
2. **The hub says which bill moved; the history API is the source of its actions.** Each hub
   message is stored raw (rule 3), then read for LegislationIDs and bill numbers. Each named bill
   is read whole from the history API (one request) and committed through the shared committer
   as the primary source (`fast.registry`, `va-lis`). The CSVs only detect change and give the
   title, patron and introduction date. Deleted history rows (`DeletionDate`) are left out.
   Versions come from the history rows' PDF links, keyed by `LegislationTextID`. VOTE.CSV is not
   read: roll calls stay with Open States.
3. **Gap fill.** After every (re)connect and every 5 minutes, a conditional GET of BILLS.CSV and
   HISTORY.CSV. Each bill whose row or history lines changed is read again. LIS rewrites the CSVs
   hourly in session, so an event the hub missed is filled within about an hour.
4. **Finding the ids.** LIS has no keyless bill list, so the first run (a backfill, rule 5: no
   events, no deliveries) walks the ids upward from `SCAN_FROM` (98,400 for 2027, below the
   oldest carried-over bill), until 25 ids in a row past the highest found are missing. That is
   about 4,100 requests once per session, saved every 50 ids, resumed by later cron starts. A
   bill BILLS.CSV lists with no known id is looked for past the highest id on gap fill cycles.
   A bill the API has but BILLS.CSV lacks waits for its title.
5. **A push runner under cron and `flock`.** Cron starts the runner every 5 minutes under
   `flock -n`, as every runner. A start that finds the lock held exits, so at most one process
   and one hub connection exist. In session a process lives 55 minutes: a listener thread holds
   the hub connection (long polls must keep flowing while the main thread commits) and
   reconnects with backoff from 1 second to 60; the main thread runs a cycle when a message
   arrives, after a reconnect, and every 5 minutes. Each cycle is one `ingest.runs` row. The
   process then exits, and the next start opens a fresh connection on the code then deployed. A
   crash costs at most 5 minutes of push, and the gap fill repairs what it missed. Out of
   session the runner reads the CSVs once a day with no hub. Listen only: the runner sends the
   negotiate and the protocol handshake and never invokes a hub method.
6. **Sessions.** LIS codes the regular session `YYYY1`. Open States stores Virginia's sessions by
   year ('2026', '2027'), so code `20271` maps to identifier '2027' and the adapter writes the
   same `core.bills` rows Open States does. From July on the current session is next year's (LIS
   carries continued bills over in July, and prefiling follows). Special sessions (`YYYY2`, ...)
   are not mapped yet; their rows are skipped.
7. **Session dates.** When Open States has not dated 2027 yet, the adapter inserts 2027-01-13
   (the second Wednesday in January, Constitution of Virginia, Article IV, section 6) to
   2027-04-30 (covering the reconvened session). Open States' own dates win (insert, do
   nothing).
8. **Freshness: 5 minutes in session**, in `ingest.freshness_targets` and spec section 5. The cron
   line is in `infra/cron/crontab`, commented out until the owner turns it on.
9. **The history API is undocumented.** Its row shape and the CSV headers are checked on every
   read; a change stops the run (`ShapeChanged`) instead of writing a guess.

## Consequence

- A hub message reaches `core.bill_events` in one cycle, seconds after it arrives. This is proved
  on fixtures (`test_k116_va_lis_db.py`), not yet live: no message arrives out of session.
- Open questions for the owner, to check in January 2027:
  - Does the hub broadcast every bill's events, or only those a page asked for? If only some,
    the gap fill carries the rest at about an hour, and the target needs another look.
  - How often HISTORY.CSV is rewritten in session (it was stale in November).
  - **Rule 6.** Virginia numbers bills per General Assembly: carried-over 2026 bills keep their
    numbers in 2027, and new 2027 bills continue from SB 842. Open States stores each year as a
    session, so one carried-over bill is two `core.bills` rows. This adapter follows Open States
    so the rows match; whether Virginia's bill key should be the two-year Assembly is for the
    owner to settle.
  - Whether to ask the Division of Legislative Automated Systems for a documented feed or a
    keyless bill list, which would replace the id walk.
- The `PoliteClient.head` docstring says the LIS CSVs ignore conditional GETs; they now answer
  304. It is left for a separate change.
