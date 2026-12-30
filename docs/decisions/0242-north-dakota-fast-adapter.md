# 0242 North Dakota fast adapter

- Date: 2026-11-27
- Task: K-144
- Builds on: decisions 0149 (section 1, the rules every fast adapter follows), 0150 (the shared
  framework), 0151 (the ND row: the keyless JSON API), 0014 (source precedence), 0107 (session
  dates)

## Context

Decision 0151 found that North Dakota's Legislative Council publishes a documented, keyless JSON
API (`https://ndlegis.gov/legislative-api-documentation`: "No authorization key is required"). The
owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter in
parallel, one session per task. This is the ND task.

The live re-check on 2026-11-26 and 27 (one `robots.txt`, a few requests at 1 per second, the
rule 13 User-Agent):

- **robots.txt** is Drupal's default: `/core/`, `/profiles/`, `/admin/`, `/search/`, `/user/*` and
  similar are disallowed. `/api/` is allowed, and there is no `Crawl-delay`.
- **Files.** `/api/data/assemblies.json` (5 KB) names each assembly and its sessions.
  `/api/assembly/69-2025/data/bills.json` (7.8 MB, 1,106 measures, special sessions included) and
  `roll_call.json` (10.7 MB, 2,234 roll calls with every member's Yea, Nay or Absent). The 70th
  assembly's files do not exist yet (404).
- **Conditional GET.** The host sends `Last-Modified` and no `ETag`, and answers
  `If-Modified-Since` with a 304 and no body. It does not compress (no `Content-Encoding` for
  `Accept-Encoding: gzip`), so a changed file costs its full size.
- **Shape.** Bills carry sponsors (with member ids), actions (with a `category` from a closed set
  of 38, the local date and time, and since 2023-24 the roll call each action names), versions (LC
  numbers and PDF URLs) and hearings. A floor action's time is always `23:59:59`, which means "no
  time". Roll calls carry the time to the second. All 2,234 roll calls' member votes add up to
  their totals.
- **How often the files regenerate in session (the task's question).** It cannot be measured
  now: the 2025-26 sessions are over, and the next session starts in January 2027. The evidence:
  - The only in-session copy in the Internet Archive, captured at 01:49:08 UTC on 2025-03-19
    (8:49 PM in Bismarck, a session day), had `Last-Modified` 01:43:09 UTC: it was 6 minutes old
    at capture, written well after the floor had adjourned.
  - Its `last_updated` field said 20:33:07 local, 10 minutes before the file was written. Today's
    file shows the same gap (`last_updated` 11:32:26 local, `Last-Modified` 17:48:23 UTC, 16
    minutes). So a regeneration seems to take 10 to 16 minutes to write, or `last_updated` marks
    the newest data rather than the write.
  - Out of session the file is still rewritten (last on 2026-11-24), so it is regenerated on a
    schedule or on a change, not by hand.

  This points to a regeneration at least every few minutes in session, which would suit a
  5-minute target. It is not proof.

## Decision

1. **Source.** An `nd-legis` adapter (`kestrel_ingest.adapters.nd_legis`) reads `assemblies.json`,
   then the newest assembly's `bills.json` and `roll_call.json`, by conditional GET
   (If-Modified-Since) through `PoliteClient`. A quiet poll costs three 304s and stores nothing.
2. **Change list.** The files have no change feed. When either file changed, both bodies are stored
   raw first (rule 3) as one raw object (the other file is fetched again in full if it answered
   304), and the cursor's per-bill digest (the bill's JSON plus its roll calls' JSON) picks the
   bills to commit. Only those go through the shared committer. Parsing the whole file takes under
   a second.
3. **Freshness.** 5 minutes in session from a file's regeneration to the stored event, in
   `ingest.freshness_targets` (`in_session_only`) and spec section 5. Cron starts the runner every
   5 minutes; out of session it polls once a day. The cron line is committed but stays commented
   out until the owner turns it on (decision 0149, section 1, rule 8).
4. **The cadence check moves to the first session week, January 2027, and the fallback waits for
   it.** The runner measures the cadence itself: every new file is an `ingest.raw_objects` row with
   its fetch time, so the gaps between new `bills.json` rows in session are the regeneration
   cadence (to within the 5-minute poll). If the median gap is longer than about 10 minutes, a
   follow-up task adds the task's fallback (the day's `/legend/chamber_calendar/` page and each
   named bill's actions page, `bill-actions/ba<number>.html`) and the target moves to 20 minutes.
   The fallback is not built now, because the task builds it only when the files are slow, and
   that is not known yet.
5. **Identity (rule 6).** North Dakota numbers its measures once per assembly, special sessions
   included (HB 1621 to 1628 are of the 2026 special sessions), and Open States keys ND by the
   assembly ('69'). The adapter keys bills the same way: session `69`, the bill type (HB, SB, HCR,
   SCR, HR, SR, HMR, SMR) and the number, so it writes the same `core.bills` rows Open States
   wrote. `ensure_nd` creates the assembly's session with no dates when it is missing; Open States
   fills the dates (decision 0107), and those dates are what put the runner in session.
6. **Precedence.** `nd-legis` is North Dakota's primary source (decision 0014, through
   `fast/registry.py`). Open States keeps running as the backstop.
7. **Mapping.**
   - Dates (rule 7): file times are Bismarck's (America/Chicago) with no offset. An action keeps
     its date; a roll call keeps its time.
   - Votes (rule 9): Yea is aye, Nay is nay, Absent ("absent or excused and not voting") is absent.
     Roll calls attach to a bill through the action that names them and through the roll call's
     own `bill` field (amendment and reconsideration votes are named only there). A roll call
     whose member votes do not add up keeps its totals, drops its casts and waits for review
     (section 15).
   - Action classes come from the source's `category`. A committee report is favorable only when
     it says "do pass". Filing with the Secretary of State is `became-law` only for a bill, and not
     after a veto that was not overridden (HB 1540 of 2025 was vetoed, the veto sustained, and then
     filed).
   - Source keys are prefixed `nd-legis/` for roll calls, hearings and committees, because those
     keys are unique across every source.
8. **Undocumented shape (decision 0149, section 1, rule 9).** The documentation gives models, not
   a schema, and the shape may change without notice. The parser checks every field it needs and
   stops the run with a `ShapeChanged` error instead of writing bad rows.
9. **Fixtures.** Recorded once on 2026-11-27 with `python -m kestrel_ingest.adapters.nd_legis.record`
   and cut to nine bills and their 25 roll calls with `...nd_legis.trim`, because the whole files
   are over the 1 MB limit. The change-detection test makes its "before" state from these files.

## Consequences

- A changed file costs 18.5 MB of transfer and, for a body not seen before, of R2 storage (raw
  objects are stored by SHA-256, so an unchanged `roll_call.json` fetched again is not stored
  twice). If the files regenerate every few minutes in session, that is a few GB a day of R2
  writes while a session runs; the owner may want to watch it.
- When `assemblies.json` lists the 70th assembly, the runner moves to it at the next poll, and
  each of its bills is new: its prefiled bills alert as introduced.
- Open States' ND session "70" runs from 2027-01-07 to 2028-05-02 (its own estimate), so the
  runner counts the whole biennium as in session and polls every 5 minutes through the interim.
  A quiet poll is three 304s, so that costs almost nothing.
- **What still needs a live run (January 2027):** the regeneration cadence (decision 4), an
  action reaching `core.bill_events` within 5 minutes of a regeneration, and the cron line turned
  on by the owner.
