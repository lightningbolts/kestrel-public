# 0261 Nebraska fast adapter: the floor agenda names the bills to read

Date: 2026-11-27

Task: K-148. Builds on decisions 0144, 0149, 0150, and 0151.

## Context

Decision 0149 ranked one fast adapter per state, and decision 0151 amended the survey. The owner approved the decision 0149 order on 2026-11-26 and chose to build every adapter in parallel, each in its own task and pull request. K-148 is Nebraska's: the Open States scraper is too slow for a lobbyist on a floor day, and the target is 15 minutes in session.

The Nebraska Legislature publishes no feed and no API. `nebraskalegislature.gov` is the official site, free, and needs no key (AGENTS.md rule 1). Its robots.txt, read on 2026-11-27, is:

```
User-agent: *
Disallow: /trans/search.php
Disallow: /bills/search_by_date.php
Disallow: /bills/search_by_introducer.php
Crawl-delay: 3
```

So the one page that would list a day's changes, `search_by_date.php`, is off limits. These pages are allowed, and the adapter reads them:

- Three calendar lists per legislative day, each as a CSV print: the floor agenda (`/calendar/agenda.php?day=D&print=csv`), the journal summary of what the day recorded (`/calendar/summary.php`), and introduced legislation (`/calendar/legislation.php`). Each row names the document (`LB737`, `LB1237A`, `LR5CA`) and its Document ID, the key of its bill page. A day with no agenda answers the CSV print with the HTML agenda page, which names no bill.
- A bill page, `/bills/view_bill.php?DocumentID=N`: the title, introducers, date of introduction, text copies, and history (newest first) with the journal date, the description, the journal page, and a link to the recorded vote.
- A recorded vote, `/bills/view_votes.php?KeyID=N`: stage, date, motion, the totals by position, and every senator by position.

## Decision

1. **Source and pacing.** The adapter `ne-legislature` (`services/ingest/src/kestrel_ingest/adapters/ne_legislature/`) reads only the pages above, through `PoliteClient` at the site's `Crawl-delay: 3` with the rule 13 User-Agent. Every payload is stored raw before it is parsed (rule 3).
2. **What a run reads.** Cron starts the runner every 5 minutes under `flock` (line commented out until the owner turns it on).
   - **First run: a backfill.** It reads the introduced list of every weekday from January to June, from the legislature's convening day (the first Wednesday after the first Monday in January) to today, to learn every document and its Document ID. Then it reads every bill page and its votes as a backfill run, which writes no events or deliveries (rule 5). Progress is saved every 25 bills, so a stopped backfill resumes.
   - **Each live run** reads 4 lists: today's agenda, today's introduced list, and the journal summaries of today and the weekday before. Each bill they name that was not read in the last 10 minutes is read again, so an action on an agenda bill reaches `core.bill_events` within 15 minutes (10 minutes plus a 5-minute cron start). Then the run continues a daily **full pass** over every known bill. In session the full pass stops after 240 seconds, so the next start can keep the agenda bills fresh.
   - **In session** means a dated `core.sessions` row of Nebraska covers today (`fast.in_session`). Out of session the runner runs once a day.
3. **Votes are read once.** A recorded vote does not change once posted, so a vote already stored raw (by URL in `ingest.raw_objects`) is read back from the raw store and not fetched again. The full pass fetches again any vote first stored in the last 2 days, to catch a late correction.
4. **Identity follows the Open States reader (decision 0144).** The numbering session is the legislature, `109` for 2025-2026 and `110` for 2027-2028. The A and CA suffixes join the bill type: LB 1237A is `LBA` 1237 and LR 5CA is `LRCA` 5, so LB 1237 and LB 1237A stay two bills. The display keeps the source form (`LB 1237A`). The one house is `ne-legislature`, and every action carries that chamber, a governor's action too (with actor `executive`), as Open States stores them, so action hashes can match (rule 8). A test checks that each form parses the same way through `parse_openstates_identifier("ne", ...)`. The fast-adapter registry makes `ne-legislature` the primary source for Nebraska (decision 0150).
5. **Stage.** Every bill is `unicameral`, so passage is final passage (`passed_both`). A resolution is not flagged `simple_resolution`, because the Open States reader does not flag it either, and the shared stage machine skips `passed_both` for a simple resolution. An adopted LR is therefore `passed_both` from both sources.
6. **Action classes** come from the history descriptions: introduction, referral (with the committee), "Placed on General File" (committee passage), "Advanced to Enrollment and Review Initial" (reading 2), "Passed on Final Reading" and "Adopted" (passage), "Indefinitely postponed" and "Failed on Final Reading" (failure), the governor's receipt, signature, veto, line-item veto, and "Becomes law without Governor's signature", an override passed or failed, and the amendment verbs filed, adopted, withdrawn, failed, and lost. A motion line (`MO581`) has no class. Any other text has no class, so the stage moves only on what the parser can name.
7. **Votes** say Aye and Nay (rule 9): Yes maps to aye, No to nay, and Present, Absent, and Excused Not Voting to present, absent, and excused. Casts must cover all 5 positions or the page is a new shape. An override needs three fifths of the 49 elected senators, cloture two thirds, and final passage a majority (two thirds with an emergency clause).
8. **Shape checks.** The pages are not a documented interface. Each parser checks the page's shape and raises `ShapeChanged` instead of guessing (decision 0149, section 1, rule 9).
9. **Freshness target.** `ingest.freshness_targets` gets `('ne-legislature', Nebraska, 15 minutes, in session only)` (migration `k148_ne_fast`), and spec section 5 lists it.
10. **Fixtures.** Recorded once on 2026-11-27 from the live site with `python -m kestrel_ingest.adapters.ne_legislature.record` (rule 14). See `services/ingest/tests/fixtures/ne_legislature/README.md`.

## Consequences

- **Known limits.**
  - A session row the runner creates has no end date, so the interim between sessions counts as in session (runs every 5 minutes). When the Open States loader writes a dated row, or someone sets the end date, the runner drops to once a day.
  - Only the primary introducers are read as sponsors.
  - An action's date is its journal date. "Approved by Governor on April 14, 2026" is dated April 17, the day the journal recorded it, as the site lists it.
  - Committee hearings ("Notice of hearing") are stored as actions with no class. The hearing schedule is not read.
  - Special sessions (`108S1`) are out of scope for this adapter. They still come from Open States.
  - A corrected vote is caught only by the full pass, and only within 2 days of first storage.
- **Needs a live run.** The legislature is out of session until the 110th Legislature convenes on 2027-01-06. Not yet proved against the live worker:
  - how soon an action appears on a bill page and in the day's lists after it happens;
  - the 15-minute bound in production;
  - that the Open States Nebraska scraper's action text, dates, and chamber match this adapter's, so action hashes deduplicate. The identity check holds, but action-level overlap is unverified.
- If the CSV print or the bill page changes shape, the affected bills or lists fail with `ShapeChanged` in the run log and stay stale. Nothing is guessed.
