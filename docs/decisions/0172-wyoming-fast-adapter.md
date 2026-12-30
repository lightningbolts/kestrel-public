# 0172 The Wyoming fast adapter

- Date: 2026-11-26
- Task: K-137
- Builds on: decisions 0149 (WY row, and section 1, the checklist every adapter follows), 0150
  (the shared framework), 0151 (no change to K-137), 0014 (source precedence), 0092 (free
  official vote sources)

## Context

Wyoming comes only from the Open States scraper today, at about 6 hours. Decision 0149 found the
Legislature's own keyless OData API at `api.wyoleg.gov`, the one the wyoleg.gov site calls, and
rated it ease 5 for 5 minutes. The owner approved the decision 0149 build order on 2026-11-26
and chose to build every adapter in parallel, one session per task.

### The live check (2026-11-26, about 11:40 PM Mountain)

About 30 requests in all, at least 1 second apart, with the decision 0003 recording User-Agent
(`Kestrel/0.0.0 (+https://github.com/lightningbolts/kestrel)`):

- **robots.txt:** `api.wyoleg.gov/robots.txt` and `wyoleg.gov/robots.txt` both answer 404, so
  nothing is disallowed. `PoliteClient` checked them again when the fixtures were recorded.
- **No key, no payment, no sign-up.** It is the Legislature's own service, so rule 1 and
  decision 0092 allow it with no ask.
- **The change list** is `BillInformations` filtered on `Year`, `SpecialSessionValue eq null`
  and `lastActionDate ge <date>`. The whole 2026 session (335 bills) is 45 KB; a filtered poll
  is about 1 KB. The answer sends no ETag or Last-Modified, so there is no conditional GET.
- **One bill** is `BillReferences?year=&billNumber=` with `select` and `expand`. `select`
  leaves out four HTML copies (bill text, digest, summary, fiscal note) and cuts the answer from
  78 KB to 8 KB for HB 2. It carries every action with a time to the second, every roll call
  with members named by position, sponsors, document paths and veto messages.
- No legislature was in session (Thanksgiving), so the posting lag could not be measured live.
  The fixtures come from the 2026 budget session (February 9 to March 6, and the Governor's
  actions to March 11). The live check of the 5-minute target waits for the 2027 general session,
  which starts in January.

## Decision

1. **`kestrel_ingest.adapters.wy_wyoleg`**, source `wy-wyoleg`, runs from cron every 2 minutes
   under `flock -n` (the line is in `infra/cron/crontab`, commented out until the owner says so).
   It is Wyoming's primary source in `fast.registry`; Open States stays as the backstop and fills
   only what this adapter lacks (decision 0014). Its freshness target is 5 minutes in session
   (`ingest.freshness_targets` and spec section 5).
2. **What it tracks.** Wyoming's `core.sessions` rows named by a year (`2026`), from this year
   and last year, as the Open States backstop creates them. Wyoming numbers bills afresh each
   year, so the year is the numbering session (rule 6): HB 2 of 2026 is
   (2026, HB, 2), the same key Open States gives `HB 2` or `HB0002`. Special sessions stay with
   Open States: their numbering and their rows in the API (`SpecialSessionValue`) were not seen.
3. **A poll.**
   - One change list request a tracked year, for bills whose last action is dated on or after
     the previous poll's day less 3 days. `lastActionDate` is a date with no time, so the cursor
     keeps a digest of each bill's last action line, date and status, and the runner fetches a
     bill only when its digest changed. A quiet poll costs one request a year.
   - Each run also re-reads 2 bills: first those with a last action in the last 3 days, then the
     rest, longest unread first. A roll call can post with no new action line: the House's failed
     override of the HB 178 veto on 2026-03-11 changed no list row. Two lines entered between two
     polls show only the second. In the last days of a session, with about 30 recently active
     bills, each is re-read about every half hour, and the rest of the session about every 6
     hours. This is a backstop, not the 5-minute path.
   - The first run, with no cursor, is a silent backfill (rule 5), saved every 25 bills. A year
     that becomes tracked after it (January's new session) is read in full by the first live run
     that sees it, so its new bills alert.
4. **The payloads are read as they are, with these rules:**
   - **The `Z` on `statusDate` and `voteDate` is false.** The times are Mountain wall-clock
     times. Across 16 bills of 2026, actions cluster from 10:00 to 17:00 with a dip at noon;
     read as UTC they would fall from 3 AM to 10 AM. HB 178's Education committee vote at
     `2026-02-19T00:30:39Z` is stored as 12:30 AM on February 19 in Cheyenne (rule 7).
   - Actions come newest first and are stored oldest first. Classes follow the lines Wyoming
     writes: "Failed Introduction", "Did not Consider for Introduction", "Died in Committee", a
     failed Committee of the Whole, "Withdrawn by Sponsor" and "postponed indefinitely" end a
     bill (`failure`); "3rd Reading:Passed" is passage; "Governor Signed", "Governor Vetoed",
     "Governor Signed and Line Item Vetoed" and "Assigned Chapter Number" are the executive's.
     A failed reconsideration motion, a failed motion to suspend the rules and "Laid Back" get no
     class.
   - **Roll calls** list members in one comma-separated string per position, with an initial as
     its own item ('Brown, G, Brown, L'). A one- or two-letter item joins the name before it.
     Every one of the 97 roll calls in the fixtures adds up. One that does not is stored with its
     counts and no casts, and fails the count check (section 6).
   - Counts print as yes, no, excused, absent and conflict. Yes and no are stored as aye and nay
     (rule 9). A member who declares a conflict does not vote, so the position is present.
   - **Committee votes** (`voteType` 'C', with negative ids) are members' votes at a committee
     meeting, counted and named, not report signatures. They are stored as committee roll calls
     with the majority-of-committee threshold. Committees are keyed by their code (`H09`), with
     the short name the action line gives ("Minerals").
   - **Thresholds.** Passage and concurrence take a majority of the members elected (Wyoming
     Constitution art. 3, sec. 26), an override two thirds of them (art. 4, sec. 8). In a budget
     session (the even years), introducing a bill other than the budget takes two thirds of the
     members elected: in 2026, 40-22 failed HB 79 in the 62-seat House. Other motions are
     `other`.
   - The API listed the HB 178 override roll call twice with one `voteID`; the parser keeps one.
   - A dead bill carries an `effectiveDate` of 3/1/2026, a placeholder. The effective date is
     stored only once a chapter is assigned.
5. **Undocumented API (decision 0149, section 1, item 9).** The shape may change without notice.
   The parser checks every field it reads, with its type, in every payload. A change raises
   `ShapeChanged`: the run closes as failed with that error, saves no cursor, and the next run
   tries again. The bills committed before it in that run were in the known shape.

## Consequences

- A quiet poll costs one request, a burst of 100 changed bills about 100 seconds. The backfill of
  two sessions is about 700 requests, 12 minutes.
- **Still needs a live run:** the 5-minute target from a floor action to `core.bill_events`, once
  the worker server is back and the owner enables the cron line, in the 2027 general session.
  That run should also confirm the false `Z` with a known floor time, check what a general
  session's introduction lines look like (no vote), and check the session row name Open States
  gives 2027.
- Hearings are not read: the API's `scheduledActions` was empty in every 2026 fixture. A later
  task can add committee meeting agendas if they appear there in session.
