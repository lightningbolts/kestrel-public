# 0003 Washington fast adapter (WSLWS) for K-05

- Date: 2026-11-19
- Task: K-05

## Context

K-05 builds the Washington adapter for Legislative Web Services (wslwebservices.leg.wa.gov), the
five pipeline steps, recorded 2026 fixtures, and a replay harness. The spec and AGENTS.md leave
these points open, or the source does not fit them as written:

1. The host's `robots.txt` is `User-agent: *` / `Disallow: /`, which conflicts with rule 12.
2. Rule 13 needs a domain and a contact email, and neither exists yet.
3. The history call (`GetLegislativeStatusChangesByBillNumber`) repeats a bill's history once per
   version label (HB, SHB, E2SHB, ...), and each copy holds an overlapping slice. History lines
   carry a date but no chamber and no time.
4. Roll calls give the motion text and the counts, not the motion kind, threshold, or result.
5. Initiatives to the Legislature (`HI IL26-001`, `SI IL26-001`) do not fit rule 6's bill key.
6. Gubernatorial appointments (SGA 9000 and up) have no bill documents. The documents call
   returns HTTP 400 for them.
7. The history call's `endDate` filters on the source's entry time, not on the action date. An
   as-of copy can lack lines of its own day, and a line can arrive later with an earlier date.
8. The spec's stage list does not say when a bill is `passed_both`.

## Decision

1. **robots.txt.** On 2026-11-19 the owner, Kairui Cheng, decided that this host's `robots.txt`
   does not apply to Kestrel's use. The host is the Legislature's documented public API, with
   no key. Kestrel still sends 1 request per second at most and its User-Agent.
   `kestrel_ingest.http.ROBOTS_EXCEPTIONS` names this host and this file. Every other host's
   `robots.txt` is obeyed.
2. **User-Agent.** The fixtures were recorded once with
   `Kestrel/0.0.0 (+https://github.com/lightningbolts/kestrel)`, with no email.
   - Live runs build the full rule 13 string from `KESTREL_BOT_DOMAIN` and
     `SCRAPER_CONTACT_EMAIL`, and refuse to start without both.
   - Both variables are in `.env.example`.
3. **One history.** `history.merge` rebuilds the history day by day.
   - A copy that repeats a run of lines already merged adds nothing.
   - Otherwise the longest overlap between the end of the merged day and the start of the
     copy is dropped, and the rest is appended.

   `history.annotate` then infers each line's chamber:
   - The bill starts in its origin chamber. After it passes, the next first reading is in the
     other chamber.
   - A line that begins "House" or "Senate", or that names "returned to House/Senate Rules",
     sets the chamber.
   - "Speaker signed" is the House and "President signed" is the Senate.
   - Governor, chapter, effective date, and delivery lines are the executive, with no chamber.

   Conference committee lines follow the same rule. They are not always right, which matters to
   K-23. Each line gets Open Civic Data classifications from a fixed list of patterns.
4. **Votes.** The owner approved this mapping on 2026-11-19:

   | Motion | motion_kind | direction | threshold |
   | --- | --- | --- | --- |
   | Any "Final Passage" motion, including "on Reconsideration" and conference reports | passage | +1 | majority_elected; two_thirds_elected for HJR and SJR |
   | Amendment number, sponsor, page, line ("2105 Penner Pg 7 Ln 26") | amendment | none | majority_voting |
   | A veto override | override | +1 | two_thirds_present |
   | Anything else (for example an appointment confirmation) | other | none | other |

   - Yea maps to aye, Nay to nay, and Absent and Excused stay as they are.
   - `result` is computed from the counts: majority of seats (98 House, 49 Senate), two-thirds
     of seats, more ayes than nays, or two-thirds of ayes plus nays. For threshold `other`,
     `result` stays null.
   - `reported_counts` uses the keys aye, nay, absent, and excused.
   - The vote `source_key` is `wa-wslws:<biennium>:<Agency>:<SequenceNumber>:<vote date>`.
5. **Initiatives.** The parser raises `NotABill` and the adapter skips them, and the run counts
   them as `skipped`. Storing initiatives as their own kind of measure is a later task. It
   needs a schema change.
6. **Appointments.** An appointment (number 9000 or more) is fetched without the documents call
   and stored with no versions.
7. **Replay.**
   - The fixtures hold every sampled bill's final payloads plus its history as of 2025-12-31
     and as of each 2026 action day.
   - The replay runs a backfill as of 2025-12-31 for the bills that had a line by then, then one
     replay run per 2026 day for the bills with a recorded copy that day. The other payloads
     exist only in their final form, so the harness drops versions, votes, and hearings dated
     after the replay day.
   - Because of context point 7, a last replay run reads the final payloads.
   - The K-05 check compares the replay's `action.added` events with each bill's final history
     less its 2025-12-31 state. That is the 2026 actions plus any older-dated line first
     published in 2026, such as SGA 9016's "Term expired." dated 2025-09-30. The check also
     requires the replay's events to equal a single load of the final payloads after the same
     backfill.
8. **Stage events.**
   - `stage.changed` is written once for each stage machine transition caused by an action this
     run added, keyed `<from>><to>`. That is why a day-by-day replay and a single load write the
     same events.
   - A bill reaches `passed_both` when it passes its second chamber, even while the chambers
     still differ on amendments (HB 1923).
   - Reconsideration undoes the last passage or failure. A veto override moves `vetoed` to
     `enacted`.
9. **Other points.**
   - Pydantic 2 is a new dependency. The owner approved it, and its license is MIT.
   - `person_id` stays null on sponsors and casts until people matching exists.
   - Text fetch jobs (`fetch_text`) are queued only by non-backfill runs.
   - A hearing item the source drops is not removed yet.
   - `hearing.changed` is also written for the other bills on the same agenda, in the same
     transaction.
   - A bill that fails is logged in the run's `errors`, and the run is then `partial`. The
     cursor (`{"through": <date>}`) is saved only when no bill failed, and the next run reads
     the cursor day again.

## Consequence

- The adapter makes about six requests per changed bill at 1 per second. A busy session day,
  with around 300 bills changed, takes about 30 minutes.
- The shared pieces are in `kestrel_ingest.pipeline` (adapter types, raw store, runs, runner,
  normalize, stage, commit, reference rows) and in `kestrel_ingest.snapshot`, so K-03 can
  reuse them. Only `kestrel_ingest.adapters.wa_wslws` is Washington-specific.
- Chamber inference and the classification patterns are heuristics. A new history phrasing
  needs a fixture and a pattern, or its line has no classification.
- The as-of fixtures approximate the daily feed. They are not snapshots taken on each day.
