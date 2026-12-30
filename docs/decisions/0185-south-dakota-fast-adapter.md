# 0185 The South Dakota fast adapter

- Date: 2026-11-26
- Task: K-142
- Builds on: decisions 0149 (the survey, section 1), 0150 (the framework), 0151 (the amendment
  that set SD at 5 minutes), 0014 (source precedence), 0092 (free official sources)

## Context

Decision 0151 found that the South Dakota Legislature's website reads every bill and every action
of a session from one keyless request, `GET sdlegislature.gov/api/Bills/BillStatus/{SessionId}`.
The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter in
parallel, one session per task; this is the SD one.

What the recording on 2026-11-26 showed:

- `robots.txt` disallows only browser logos, `/Unsupported.js` and `/pdfviewer`. `/api/` is
  allowed. No key, no sign-in. The API is the Legislature's own, behind its website, but
  undocumented, so decision 0149's rule 9 applies: its shape may change without notice.
- BillStatus for the 2026 session (SessionId 71): 666 bills, 5,599 actions, 3,663,631 bytes,
  `cache-control: public,max-age=60`, no ETag or Last-Modified. Read again 61 seconds later, the
  body was byte for byte the same.
- BillStatus carries no sponsors, no versions, and no member votes. `/api/Bills/{BillId}` has the
  sponsors and keywords, `/api/Bills/Versions/{BillId}` the printed versions, and
  `/api/Votes/{VoteId}` each roll call by member.
- The vote counts inside BillStatus are not always right: vote 83468 shows 0 excused there and
  5 excused in `/api/Votes/83468`, whose names add up to its own counts.
- `ActionDate` is the start time of the meeting, not the time the action was posted, so the
  posting lag is still unknown.
- Open States names SD sessions by the API's `Year` ('2026', '2025s') and bills by type and number
  ('HB 1001'); its action text is `StatusText`, else `Description`.

## Decision

1. **`kestrel_ingest.adapters.sd_legislature`** (source `sd-legislature`) is South Dakota's
   primary source in `fast/registry.py`, with a 5-minute target in session.
2. **A poll is one request.** Cron starts the runner every 5 minutes (once a day out of
   session). Since there is no validator to send, the cursor keeps the SHA-256 of the last
   BillStatus body processed in full. An identical body is not stored or parsed, so the poll writes
   only its run log. A changed body is stored raw, and each bill's entry is compared with the
   digest committed last.
3. **Only changed bills are fetched**: detail, versions, and every roll call the bill's actions
   name (2 + n requests at 1 per second), each stored raw before parsing. Roll calls are fetched
   again each time their bill changes, which keeps each snapshot whole (the committer compares
   whole snapshots). In session the runner fetches no new bill after 150 seconds. The bills left
   keep their old digests, so the next run takes them first from the same body.
4. **Versions are rechecked once a day.** An engrossed version is often posted hours after the
   action that made it, and BillStatus does not change when it is. Once a day the runner reads the
   versions of each bill that changed in the last 3 days and fetches the bill again when they
   changed.
5. **As the primary, the adapter writes what Open States no longer writes for SD bills**:
   sponsors (the prime sponsors from both chambers, cosponsors, and for a committee's bill the
   committee and the agency that asked for it), versions (the PDFs at
   `mylrc.sdlegislature.gov/api/Documents/{DocumentId}.pdf`), roll calls, and hearings. A hearing
   comes from each "Scheduled for hearing" action, keyed by the agenda document all of that
   meeting's bills share.
6. **Actions hash the same as Open States' (rule 8).** The text is `StatusText`, else
   `Description`. The chamber is the acting body ('H' or 'S'), carried over from the action before
   when the body is a joint or conference committee. "Signed by the Governor" has no chamber.
   This copies the scraper, so the committer stores each action once when both sources have it.
   The committee goes in `committee_ref` (decision 0118), outside the hash.
7. **Classification** comes from the action text, the body (committee or floor), and the result
   (`P`, `F`, `D`). "Deferred to the 41st legislative day" is a death, because the 41st day comes
   after the session ends. A floor "Do Pass" that fails is a failure until a "Reconsidered" that
   passes undoes it. Tabling, withdrawal and a committee "do not pass" are not deaths.
   Commemorations and House or Senate resolutions stay in one chamber (`simple_resolution`).
8. **Roll calls**: Yea becomes Aye (rule 9). The counts come from `/api/Votes/{id}`, not
   BillStatus. A committee vote has no committee row (`committee_source_key` is empty); its motion
   names the committee ('House Agriculture and Natural Resources: Do Pass Amended'). Upserting
   Open States' committees from here could rename them. Thresholds are a guess: majority of the
   elected members on the floor, two-thirds for a veto override.
9. **Shape checks.** Every payload is checked before parsing, and an unknown shape, bill type or
   vote position raises `ShapeError`, so no bad rows are written.
10. **Sessions**: `/api/Sessions` is read once a day, and `CurrentSession` names the session to
    poll. The adapter creates the session row with no dates if it is missing; Open States dates it
    (its scraper's start and end dates), and a session with no end date would always read as in
    session. When the current session changes (in January), its bills arrive live and alert as new
    bills.
11. **Fixtures** are recorded once by `python -m kestrel_ingest.adapters.sd_legislature.record`:
    the Sessions list, the whole 2026 BillStatus (195 KB gzipped), and eight bills with their
    details, versions and 25 roll calls. SD is not in session in November, so the fixtures are
    the 2026 session's final data. The before side of the change test is the same payload with
    the actions from February 6 on taken out.
12. **The cron line is committed but off** until the owner says so (decision 0149, section 1).

## Consequences

- A poll costs about 3.7 MB, 12 times an hour in session, and stores nothing when nothing
  changed. A busy floor day of about 100 changed bills costs about 500 small requests, spread over
  the runs by the 150-second budget.
- A bill recalled from committee after its 41st-day deferral stays dead in the stage machine.
  SB 6 of 2026 was recalled and then tabled, so its stage is right; a recalled bill that passes
  would need a reconsideration class on "Recalled".
- Still to check in a live session (January 12, 2027): how soon an action appears in BillStatus
  (the 5-minute target assumes a short posting lag), whether a version is posted within the 3-day
  recheck, and whether the session row is dated before the first poll.
