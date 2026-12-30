# 0173: The Hawaii fast adapter

- Task: K-145
- Date: 2026-11-27
- Builds on: decision 0149 (fast adapter survey, section 1, the HI row, and the section 3 ask to
  the Hawaii LRB), 0151 (the HI target of 5 to 10 minutes), 0150 (the shared fast adapter
  framework), 0014 (source precedence), 0003 (the fixture recording User-Agent)

## Context

On 2026-11-26 the owner approved the order in decision 0149 and chose to build every adapter in
that list in parallel, each as its own task, rather than one at a time. K-145 is the Hawaii row.

The task says it waits until the Hawaii Legislative Reference Bureau confirms that Kestrel may
use the `data.capitol.hawaii.gov` host (decision 0149, section 3). No one has asked the LRB yet,
and that question is the owner's to send. The owner's parallel build order came after the task
was written, so the adapter is built and tested on recorded fixtures now, and its cron line
stays off until the LRB answers and the owner turns it on.

What the hosts did on 2026-11-27, with the decision 0003 recording User-Agent:

- `www.capitol.hawaii.gov/robots.txt` answered Cloudflare's "Attention Required" page with a
  403, as in the survey. Every `www.` page does the same.
- `data.capitol.hawaii.gov/robots.txt` answered 200: `User-Agent: *`, `Allow: /`, and
  `Disallow` lines only for `*.axd`. Every path the adapter reads is allowed.
- `data.` serves the same ASP.NET pages as `www.`. The status report links still point at
  `www.`; the adapter rewrites nothing and builds its own `data.` URLs.
- The pages send no ETag or Last-Modified and no gzip, even with `Accept-Encoding: gzip`, so a
  poll can't be conditional.
- With `active=true`, the six reports for 2026 hold 1,260 HB, 1,677 SB, 216 HR, 209 HCR, 195 SR
  and 203 SCR rows: 3,760 measures in 9.4 MB. The HB report took about 1 second.
- A maintenance notice says the 2026 session moves to the site's Archives on 2026-11-30.

## Decision

1. **Change list.** Each run reads the six status reports (`advreport.aspx`, `report=deadline`,
   `active=true`), one per measure type. Gubernatorial messages (GM) are appointments, not
   measures, and are left out. All six go to R2 and `ingest.raw_objects` as one raw object
   before they are read (rule 3). Each row's version label and current status line (chamber,
   date, text) is hashed. A measure is read again only when its hash differs from the one the
   cursor last committed, or when it is new. A report whose row count differs from its own
   "N records returned" line, or that is not a report at all (a block page), fails the run, so
   a broken page never looks like quiet measures.
2. **Measure pages.** A changed measure costs one request,
   `session/measure_indiv.aspx?billtype=..&billnumber=..&year=..`. Its history rows are read in
   date order. `S` maps to `hi-upper`, `H` to `hi-lower`, and `D` (Data Systems, as in "Carried
   over to 2026 Regular Session") to no chamber. The text is kept as printed, so the rule 8 hash
   matches the Open States copy of the same row, which reads the same table cell.
3. **Votes.**
   - A committee vote line names every member: "5 Ayes: Representative(s) ...; Ayes with
     reservations: ...; Noes: none; and 1 Excused: ...". It is stored as a committee roll call
     with every cast. An aye with reservations is an aye. The House counts those ayes in its
     printed aye count, so that count is the reported aye count. A count that leaves them out
     has them added back. A Senate line with two committees ("The votes in JDC were as
     follows") gives one vote per committee.
   - Conference managers' votes are stored the same way, one per chamber.
   - A name with an initial ("Lee, M.") stays one name.
   - A Senate floor line ("Ayes, 25; Aye(s) with reservations: none . 0 No(es): none. 0
     Excused: none.") names only the noes and the excused. It is stored with its counts and no
     casts, so `counts_match` is null rather than false.
   - A House floor line ("with none voting aye with reservations; none voting no (0) and none
     excused (0)") prints no aye count. It stays an action and is not stored as a vote. Turning
     it into a vote would mean deriving the ayes from the roster.
   - A committee vote keeps its committee in the motion text and in the action's
     `committee_ref` (decision 0118). It does not create `core.committees` rows named only by an
     acronym.
4. **Sessions.** Open States stores Hawaii one session per year ('2025', '2026'), with no
   numbering rule. A carried-over bill is therefore two Kestrel bills, one per year, although
   Hawaii numbers its measures per biennium (rule 6). The adapter writes into the session of the
   current year, so it lands on the same rows as the backstop and adds no third copy. Folding
   Hawaii's two years into one biennium is a separate change, with a migration of the stored
   bills, and is left open here. The adapter never creates a session. Until Open States creates
   the year's row, each run records an error and reads nothing.
5. **First run, new year, carried-over bills.**
   - With no cursor, the run is a silent backfill of every listed measure (rule 5). It saves
     its progress every 25 measures and resumes without reading the reports again.
   - When the year changes, the cursor starts over, and every measure of the new session is
     news.
   - A measure Kestrel does not hold yet whose history starts before this year (a bill carried
     over into the second year) is written as a backfill, so a year of old history does not
     alert.
6. **Failures.** A measure whose page fails is read again by the next runs, up to 10. Then the
   run reports it and takes its line as read. A measure that failed in the backfill is retried
   as a backfill, so its history stays silent.
7. **Precedence.** `hi-capitol` is registered in `fast.registry` for Hawaii, so
   `precedence.primary_source` names it and Open States becomes the backstop (decision 0014).
8. **Freshness and cron.** The target is 10 minutes in session (TASKS.md; decision 0151 allowed
   5 to 10). `ingest.freshness_targets` gets `('hi-capitol', Hawaii, 10 minutes, in session
   only)`. The cron line runs every 5 minutes. At 9.4 MB a poll, that is about 110 MB an hour in
   session; a faster poll is not worth the bandwidth for dated status lines. The line is
   committed commented out.
9. **Fixtures** were recorded once on 2026-11-27
   (`python -m kestrel_ingest.adapters.hi_capitol.record`): the six 2026 reports and eight
   measure pages (HB 328, HB 472, HCR 4, HR 3, SB 99, SB 278, SB 3262, SCR 20). They were
   recorded at 1 request per second with the decision 0003 recording User-Agent, because the
   archbox has no `KESTREL_BOT_DOMAIN` or `SCRAPER_CONTACT_EMAIL`. The session is over, so no
   change could be recorded live. The before state of the change-detection test is the recorded
   page with its newest status rows taken out, and the report row set back to match.

## Consequence

- In session, a status line change reaches `core.bill_events` within one cron interval (5
  minutes) plus a poll (about 15 seconds for the reports, plus 1 second per changed measure).
  That is within the 10-minute target. On a heavy floor day, about 300 changed measures take
  about 5 minutes more.
- Known gaps:
  - Hearings come only as action lines ("Bill scheduled to be heard by AGR on ..."), not as
    `core.hearings` rows.
  - House floor votes have no vote rows (section 3).
  - Committee votes are not linked to `core.committees`, except through the action's
    `committee_ref`.
  - Rule 6 for Hawaii's biennium is open (section 4).
  - Whether Open States' Hawaii actions hash the same as this adapter's is shown by the shared
    table cell, not by a test. There is no recorded Open States Hawaii payload.
- Not proven without a live worker and the LRB's answer:
  - the latency from a status change to its event in session;
  - the first production backfill's size and time;
  - the 2027 report URLs before and after the session opens;
  - whether the `data.` host keeps answering;
  - the cron line, which stays off.
