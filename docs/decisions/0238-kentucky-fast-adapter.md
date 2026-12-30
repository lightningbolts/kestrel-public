# 0238 Kentucky fast adapter on the Legislative Record

- Date: 2026-11-26
- Task: K-125
- Builds on: decisions 0149 (KY row, section 1 rules), 0150 (the fast adapter framework), 0151 (the KY row: the Record is compiled after each legislative day), 0014 (source precedence), 0092 (official free sources)

## Context

Kentucky comes from the Open States scraper today, at about 6 hours in session. The Legislative Research Commission (LRC) publishes each session's Legislative Record as static pages under `apps.legislature.ky.gov/record/<session>/`. This is the legislature's own source. It is free and needs no key, so decision 0092 approves it in advance (AGENTS.md rule 1). The owner approved the decision 0149 order on 2026-11-26 and chose to build every adapter in parallel, one session per task. This task is one of those sessions.

Checked on 2026-11-26 with the rule 13 User-Agent, at 1 request per second:

- `apps.legislature.ky.gov/robots.txt` answers 404, so nothing is disallowed. The `legislature.ky.gov` robots.txt disallows only SharePoint folders that we never read.
- The HTML pages send no `ETag` and no `Last-Modified`. The PDFs send both, and the site answers a conditional GET with a 0-byte 304. The recorder checked this on `hb1/vote_history.pdf`.
- **Proceedings pages.** `proceedings_House.html` and `proceedings_Senate.html` list what each chamber did on its latest legislative day, grouped by action ("Introduced", "Referred", "Passed", and so on). Every line names a bill page.
  - The page shows no date.
  - Its footer says "Last updated: <time> EST". Every Record page shows the same time, so it is when the whole Record was last compiled.
  - On 2026-11-16 at 9:31 AM, seven months after sine die, the Record was compiled again. A new stamp does not mean new proceedings.
- **Bill pages** (`hb1.html` and so on) keep the bill's whole dated action list. They also carry the title, sponsors, documents, index headings, and a link to `hb1/vote_history.pdf`.
- **Vote history PDFs** have a text layer. Each page is one floor roll call.
- **Committee vote pages.** `committee_votes_House.html` and `committee_votes_Senate.html` link one PDF per legislative day. Those PDFs are scanned images with no text layer: day 53 is 1.9 MB with no text, and day 59 says "No committee votes for this day."

### Do the pages change during the day?

Decision 0151 quotes a university guide: the Record is compiled after each legislative day. The live session is over (sine die was April 15, 2026), so the intraday refresh can't be seen until the 2027 session. It convenes January 5, 2027. The file dates that were recorded show this:

- HB 1's vote history PDF was modified on 2026-03-17 at 7:33 PM Eastern. That is the same day as the Senate's override vote at 2:17 PM, about 5 hours later.
- The PDFs of bills acted on the last day (April 15) were modified on April 16 at 2:30 AM Eastern, overnight.
- HB 869's page lists the Governor's signature of April 27, after sine die. Bill pages keep changing after the session ends.

So the Record changes at least the same evening, and sometimes overnight. It is not known whether it also changes during the day. The first session week in January must log the stamp of each poll.

## Decision

1. **Adapter.** The package is `kestrel_ingest.adapters.ky_lrc`, with source `ky-lrc`. The runner is `python -m kestrel_ingest.adapters.ky_lrc.live`, on the K-105 framework (`fast.live.run_cycle`, `pipeline.runner.run_refs`). It is the primary source for Kentucky in `fast/registry.py`. Open States stays as the backstop.

2. **Session.** The session comes from the Kentucky `core.sessions` rows that Open States writes: the dated session that covers today, else the latest one. Its identifier gives the Record's code ('2026RS' becomes `26RS`, as in the Open States scraper). If no dated session exists, the run stops with an error. When the session changes, a new silent load starts (item 4).

3. **The poll.**
   - Every 15 minutes in session, and once a day out of session (decision 0149 rule 6), the runner reads both proceedings pages. That costs 2 requests and about 75 KB.
   - If a page's bytes are the same as last time, nothing is stored (rule 4).
   - If the bytes are new, the page is stored raw (rule 3) and parsed. The runner then reads again every bill the page names, but only if one of two things changed:
     - what the page says, compared as a digest of its lines without the stamp;
     - the compile stamp.
   - For each bill it reads the bill page, then the PDF with a conditional GET. An unchanged PDF answers 304, and the stored raw copy is parsed again, so the snapshot keeps its votes.
   - A last legislative day names about 70 to 130 bills per chamber, so one change costs at most a few hundred requests.
   - A bill that fails is retried at the next start and dropped after 5 failures.
   - **Limit.** A proceedings page holds one day. If the Record compiles two days between two polls, a bill named only on the first day is caught only when a later day names it again, or by the Open States backstop. A 15-minute poll makes that very unlikely.

4. **First run.**
   - With no cursor, or a cursor for an earlier session, the run is a backfill: no events and no deliveries (rule 5).
   - It reads the four bill and resolution lists and writes every measure. 26RS has 939 HB, 354 SB, 141 House and 303 Senate resolutions: 1,737 pages plus their PDFs, under an hour at 1 request per second.
   - Progress is saved every 25 bills, so a stopped run resumes. A bill that fails in the backfill is written silently when its retry succeeds.
   - The backfill ends by reading the day's proceedings as the starting point.
   - In a live run, a bill the adapter has never written (introduced after the backfill) is written live, so its introduction alerts.
   - A new session's first load is also silent. Bills prefiled before January come from Open States with their own alerts.

5. **Actions follow the Open States reading of the same page**, so the action hash (rule 8) of an action both sources hold is the same. The takeover (decision 0014) then reuses the Open States row instead of adding a twin.
   - Each text node of an `<li>`, and of the `<strong>` inside it, is one action.
   - The chamber is the one the text ends with: "(H)" or "House" is the House, "(S)" or "Senate" is the Senate.
   - Otherwise the chamber is the one the bill is in. That starts at the origin and moves at each "received in House" or "received in Senate".
   - Dates are the page's `MM/DD/YY`. They are legislative dates in Kentucky's own time zone (rule 7).
   - The classifications are our own, because Open States marks "enrolled, signed by" as passage. Two examples:
     - "delivered to Secretary of State (Acts Ch. N)" means the bill became law, and gives `session_law_cite` '2026 Ky. Acts ch. N'.
     - The tally that follows "veto overridden" on the same day ("passed 77-14-1") is the override, not a second passage.
   - The Governor's steps have the executive as actor.

6. **Votes.**
   - Each page of `vote_history.pdf` is one roll call. Its key is `<code>/H/RCS<n>` for the House, or `<code>/S/RSN<n>` for the Senate.
   - Names are read by their position on the page with `pypdfium2`, which the repo already uses. Names sit in 102-point columns, and a space inside a name ("Huff T", "Tackett Laferty") is about 2 points wide.
   - Positions:
     - YEAS is aye and NAYS is nay (rule 9);
     - the House's ABSTAINED and the Senate's PASSES are present;
     - NOT VOTING is not_voting.
   - The PDF prints no result, so the adapter computes one:
     - Passage and veto override need a majority of the members elected (Kentucky Constitution, sections 46 and 88): 51 of 100 in the House, 20 of 38 in the Senate.
     - Every other motion needs more ayes than nays.
   - A roll call whose names don't add up to its counts has its casts left out and is marked as failing the count check. It does not happen in any recorded PDF.

7. **Sponsors, documents, and subjects.**
   - The first sponsor listed is the primary sponsor, and the rest are cosponsors. A one-sponsor page says "Sponsor", not "Sponsors".
   - The "Bill Documents" links become versions, keyed by file name: `orig_bill`, `bill`, `acts`.
   - The index headings of the original version become the subjects. The summary of the original version becomes the description.

8. **Not read.** The committee vote PDFs are not parsed, because they are scanned images and reading them would need OCR. Committee actions still arrive through the proceedings lines ("Reported favorably to Rules") and the bill pages.

9. **Freshness.**
   - The target is 15 minutes, in session only. It is in `ingest.freshness_targets` (migration `k125_ky_lrc`), in `schema.sql`, and in spec section 5, which reads "15 min after the Record posts".
   - As decision 0151 says, the bound is the Record's own compile: about once each legislative day, the same evening or overnight.

10. **Cron.** The line is in `infra/cron/crontab`, commented out (`4-59/15`, under `flock -n`). It is not deployed until the owner says so (decision 0149 rule 8).

11. **Shape checks.** A proceedings page with no "Proceedings of the House/Senate" heading, a bill page with no heading or Title row, an action row with no text, or a PDF page that does not read as a roll call raises `ShapeChanged`. That bill fails and is retried; nothing is guessed.

## Consequences

- Kentucky bills reach `core.bill_events` within 15 minutes of the Record's compile, instead of about 6 hours.
- The fixtures in `services/ingest/tests/fixtures/ky_lrc` were recorded once on 2026-11-26 from the 2026 Regular Session, which was over (decision 0149 rule 7). The parser, idempotency, change detection, backfill silence and vote sum tests run on them. Before-and-after states are built from the recorded pages inside the tests.
- **Waits for a live run in January 2027:**
  - how often the Record compiles during a session day (log the stamp of each poll);
  - the measured delay from a floor action to `core.bill_events`;
  - the full backfill of 27RS on the worker;
  - the takeover of the Open States Kentucky rows. Run a check of `core.bill_actions` for twin actions on a few bills after the first backfill.
- If the takeover finds twins (an Open States action whose text or chamber differs from ours), they stay as Open States rows. The committer does not remove another source's actions. That is a shared fix for every fast adapter, not part of this task.
- Special sessions use the same code rule ('2024SS' becomes `24SS`). No special session was recorded.
