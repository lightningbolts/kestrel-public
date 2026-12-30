# 0225: The Pennsylvania fast adapter on palegis.us

- Task: K-108
- Date: 2026-11-26
- Builds on: decision 0149 (fast adapter survey, the PA row and section 1), 0151 (the House
  Daily Session Update), 0150 (the fast adapter framework), 0152 and 0153 (floor hints settled
  by the official record), 0095 (a state's own roll call feed), 0092 (free vote sources)

## Context

The owner approved the decision 0149 order on 2026-11-26 and chose to build every adapter in
parallel. K-108 is the third adapter in that order. Pennsylvania's General Assembly publishes
three free sources on `www.palegis.us`, with no key:

- **The Bill History XML** (`/data/file?documentType=BillHistoryData&session=2025_0`): one zip
  for the session, rewritten about hourly on weekdays. On 2026-11-26 it was 1.7 MB (one 19.9 MB
  XML file, 5,290 bills). It sends no ETag or Last-Modified header. Its Content-Disposition file
  name carries the export time (`PA-Bill-History-2025-RegularSession-202611261932.zip`), and a
  HEAD returns the same name. Each `<bill>` has a `lastUpdate`, its sponsors, its printer's
  numbers, and its action history.
- **The House and Senate votes RSS** (`/house/rss/session/votes`, `/senate/rss/session/votes`):
  one item for each roll call, linking to a summary page with every member's vote.
- **The House Daily Session Update RSS** (`/house/rss/session/reports`): a report posted at
  adjournment that lists each bill passed, concurred in, and resolution adopted, with tallies.
  The report says it is not an official record.

`robots.txt` on 2026-11-26 held one group, for the UserWay accessibility scanner, and no `*`
group, so every path is allowed for other agents:

```
User-agent: ... UserWay/Scanner
Allow: /legislation/bills/2023/*
Disallow: /cfdocs/
Disallow: /cfdocs/*.*
Disallow: /legislation/bills/*
```

The adapter still sends 1 request a second per host and the rule 13 User-Agent. It never uses
the legacy `legis.state.pa.us` host (`Crawl-delay: 5`).

## Decision

1. **Two runners, two sources.**
   - `pa_palegis.live` (source `pa-palegis`, Pennsylvania's primary source, 1 hour target) reads
     the Bill History XML. It sends a HEAD first; an unchanged export name ends the run with
     nothing stored. Otherwise it downloads the zip, stores it raw (rule 3), and commits only
     the bills whose `lastUpdate` changed. The same bytes under a new name are compared by
     SHA-256 and write nothing (rule 4).
   - `pa_palegis.votes` (source `pa-palegis-votes`, 5 minute target, not a primary source)
     reads the three feeds, fetches each new roll call page once, and writes it with
     `commit_bill_votes`. `pipeline.precedence.ROLL_CALL_SOURCE` names it for Pennsylvania.
     It must be a separate source from the bill runner, because `commit_snapshot` treats the
     votes stored under its own source as the snapshot's, and would remove the roll calls a
     Bill History snapshot does not carry.
2. **Roll calls on a bill Kestrel lacks wait.** A resolution can be offered and adopted between
   two bill runs. Its roll call waits in the cursor, with no request for the page, until the
   bill runner brings the bill, for at most 3 days. A roll call on no measure (the master roll
   call, a journal, a recess) is noted and never fetched.
3. **The House Daily Session Update gives hints.** Each floor result becomes a row in
   `core.early_actions` (source `pa-house-session`, labeled "PA House Daily Session Update"),
   and the first time, one `action.added` event that says it is not yet the official record.
   When the Bill History XML brings the action, `early.settle` confirms it with no second alert,
   or corrects it with exactly one. The recorded fixtures hold a real case: the November 10,
   2026 report gives HR 654 as adopted 202-0, while the roll call and the Bill History say
   200-2. `pipeline.early.HINT_JURISDICTIONS` now names Pennsylvania next to Congress, and
   `floor_kind` reads Pennsylvania's wording when the chamber is `pa-lower` or `pa-upper`:
   "Third consideration and final passage", "Final passage", "Adopted", and "House (or
   Senate) concurred in ... amendments", each with a "defeated" or "not" form that fails. On a
   first run the reports already posted are noted, not read, because the Bill History XML holds
   their actions.
4. **Bill identity.** The session identifier is `2025-2026`, as in Open States. Bill types are
   HB, SB, HR, and SR, and the base number drops its leading zeros (rule 6). The subtype gives
   the classification: B and A (appropriation) are bills, J a joint resolution (a proposed
   constitutional amendment, numbered as a bill), R a resolution, and C a concurrent
   resolution. Only an R-type R-subtype measure is a simple resolution.
5. **Dates.** An action is dated by the date in its own text ("Referred to INSURANCE, Sept. 2,
   2025"), in Eastern time (rule 7). The `<date>` element is the day the line was entered, and
   is used only when the text has no date ("In the Senate"). Lines that begin "(Remarks see
   ... Journal Page" point at the journal and are left out.
6. **Votes.** Yea becomes aye, Nay becomes nay, No Vote becomes not voting, and Leave becomes
   excused (rule 9). Reported counts are kept as "yea", "nay", "not voting", and "excused". A
   roll call title that names only the measure is the vote on the measure itself: "Final
   passage" for a bill, "Adoption" for a resolution. A bill's final passage and concurrence need
   a majority of the members elected (PA Const. art. III, secs. 4 and 5: 102 in the House, 26 in
   the Senate); a resolution needs a majority of those voting. Members are linked to people by
   chamber and district through `core.person_roles`; an unmatched member is stored by name and
   member id.
7. **Fixtures.** The full zip and feeds are over the repo's 1 MB file limit, so the recorder
   (`pa_palegis.record`) kept eight bills and the feed items about them, cut at their own
   element boundaries. Each kept element is the source's bytes, unchanged; only the export's
   `totalDocuments` is set to the number kept. The legislature keeps no earlier export, so the
   "before" side of the change-detection pair is made from the recorded files at test time: the
   morning of October 21, 2026.
8. **`Response.disposition`.** `PoliteClient` now keeps the Content-Disposition header, which is
   optional, so other callers are unchanged.

## Consequence

- Pennsylvania gets roll calls within 5 minutes of the votes feed, House floor results at
  adjournment, and every other action within an hour of the export.
- Open States stays the backstop for Pennsylvania. A difference between its action wording and
  the Bill History's could repeat an action from the backstop; the first live week must compare
  the two.
- The two cron lines are in `infra/cron/crontab`, commented out until the owner turns them on.
