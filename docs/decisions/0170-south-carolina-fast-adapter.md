# 0170 South Carolina fast adapter

- Date: 2026-11-26
- Task: K-133
- Builds on: decisions 0149 (section 1, the checklist every fast adapter follows), 0150 (the
  shared fast adapter framework), 0151 (the SC amendment: `statusact.php` as the change list),
  0014 (source precedence), 0092 (free official vote sources)

## Context

Decision 0149 ranked South Carolina 28th, with a rotation of about 3,500 static bill pages and a
freshness of about an hour. Decision 0151's second read found `statusact.php` ("Legislation
Search by Status Activity"), a date-range report on scstatehouse.gov that lists every measure
with an action in the range, each with its whole dated history. The owner approved the decision
0149 order on 2026-11-26 and chose to build every adapter in parallel, so this task runs now,
beside the others, not at its rank.

The re-check on 2026-11-26 (Thanksgiving; the 2026 session ended in May, so no posting lag could
be measured):

- `robots.txt` is unchanged: `User-Agent:*` with `Disallow:` `/images/`, `/jpeg/`, `/gif/`,
  `/dashboard/`, `/sys/`, `/query`, `/votehistory` and `/pdfvotehistory.php`. `statusact.php` and
  the bill pages under `/sess126_2025-2026/bills/` are allowed. No `Crawl-delay`, no key, no
  login. The site is the Legislative Services Agency's own.
- The report answers a GET with the form's fields in the query string as it answers the form's
  POST. Two reads of one report are byte-identical. An empty range says "0 bills found." in
  about 28 KB.
- Sizes: the Senate measures for one session day (May 7, 2026) are 54 measures in 595 KB; the
  House measures for May 5 to 7 are 133 measures in 1.6 MB; the House measures for all of
  March 2025 are 2.5 MB. A request took under 2 seconds.
- The report's "Printer Friendly" link returns a PDF, so the adapter reads the HTML report.
- Each measure in the report carries its type, sponsors (member and committee links), title,
  and a `billactions` table of date (MM/DD/YY), body (House, Senate, or blank for the Governor),
  and action. The report holds no versions. The bill page holds the short summary and the list
  of printed versions (`prever/<n>_<YYYYMMDD>.htm`), in two layouts (an enacted bill's page is
  older).

## Decision

1. **The `sc_statehouse` adapter** (`kestrel_ingest.adapters.sc_statehouse`, source
   `sc-statehouse`) is South Carolina's primary source (decision 0014). Open States keeps running
   as the backstop.
2. **The change list is two GETs a poll: the `H` and `S` reports, not `HC` and `SC`.** The task
   named `HC` and `SC` (activity in each chamber). `H` and `S` select by the measure's own
   chamber, so each measure is in exactly one report, and a day whose only action is the
   Governor's (signed, vetoed, "Act No.") is still listed. A blank body is not a chamber, so the
   chamber reports could miss those days.
3. **Window.** A live run reads from yesterday (or the last day read, if earlier) to today, so an
   action entered late with yesterday's date is still seen. A measure is committed when its
   parsed entry (type, title, sponsors, actions) differs from the digest the cursor last
   committed. The digest is made from the parsed fields, because the report marks the actions
   inside its date range in red, so the same measure's HTML differs between ranges.
4. **Unchanged reports are not stored again.** When both reports' bytes match the last read of
   the same range (kept in the cursor as SHA-256), nothing is stored or parsed: the payload is
   already stored under the earlier run's raw object row, and rule 4 says a fetch that finds no
   change writes nothing but the run log. A pending retry or recheck forces a fresh store and
   parse.
5. **One bill page per changed measure**, for the summary and the versions, because the
   committer adds no versions from a secondary source once a primary exists (decision 0057). A
   new version is often printed after the action that made it, so each measure a live run
   commits has its page read once more on the first run an hour or more later. An unchanged page
   writes nothing. A measure with no printed version listed yet takes its own bill page as its one
   version; the printed version replaces it when it is listed.
6. **No roll calls.** The action text carries totals ("Roll call Ayes-24 Nays-19"), but member
   positions are on `votehistory.php`, which robots.txt disallows. A roll call stored with totals
   and no casts would fail the vote-sum check, and it would block Open States' copy of the same
   roll call (decision 0095 matches by chamber, date, ayes and nays). So this adapter writes no
   `core.votes`, and the totals stay in the action text. The owner's ask to the LSA for
   `votehistory` (decision 0151, section 3) would change this.
7. **Matching Open States.** The bill type is the chamber letter (`H`, `S`) and the identifier
   `H 3021`, the session identifier is `2025-2026`, and the classification follows Open States'
   (`bill`, `joint resolution`, `concurrent resolution`, `resolution`), so the adapter writes onto
   the rows the Open States backfill made. A journal page reference ("(Senate Journal-page 9)") is
   left out of an action's description, as Open States does, so one action hashes the same from
   both sources. The version URLs are the absolute `prever` URLs Open States stores.
8. **Sponsors.** The first name after "By" is the primary sponsor; the rest are cosponsors. A
   committee can be the sponsor ("By House Ways and Means"); it is stored by name, with no member
   id.
9. **Classification.** Written for South Carolina's own phrases: "Prefiled" is filing;
   "Introduced and read first time", "Introduced and adopted" (a resolution), "Referred to
   Committee on ..." (with the committee named for decision 0118), "Committee report: Favorable
   ...", "Read third time and sent to/returned to/enrolled" (passage), "Adopted, sent to ..."
   (passage), "Ratified R n" (sent to the Governor), "Signed By Governor", "Vetoed by Governor",
   "Veto overridden", and "Act No. n" (became law). "Effective date" and "Scrivener's error
   corrected" carry no class.
10. **Backfill.** With no cursor, the run reads the reports one month at a time, from the
    November before the biennium's first January to today. Every report carries each measure's
    whole history, so a measure is committed once, the first month it appears, with its bill
    page: about 3,500 pages, about an hour at 1 request a second. The cursor is saved every 25
    bills and after every month. A bill the backfill fails is retried by later runs and still
    written as a backfill.
11. **Sessions.** The biennium is numbered by the site (126 for 2025-2026). The runner adds the
    `core.sessions` row only where none exists, starting on the second Tuesday in January
    (S.C. Const. art. III, sec. 9), with no end date; the Open States row, when present, carries
    the end. A new biennium starts live from the last day read.
12. **Freshness target: 10 minutes in session**, as the task names. Cron starts the runner every
    5 minutes under `flock -n`. The cron line is committed but not deployed until the owner says
    so (decision 0149, section 1, rule 8).
13. **The pages have no published schema** (decision 0149, section 1, rule 9). A report whose
    "N bills found" count differs from the measures listed, an action table with a row the
    parser cannot read, an unknown body or measure type, or a version list it cannot read raises
    `ShapeChanged` instead of storing a partial bill. The shape may change without notice.

## Consequences

- South Carolina actions can reach `core.bill_events` within one 5-minute cron cycle of being
  posted to the report. The posting lag in session is unverified: the live check waits for the
  127th General Assembly, which convenes on January 12, 2027.
- A busy session day costs two reports of up to about 1 MB each every 5 minutes, but only when
  they change, plus one bill page per changed measure and one recheck an hour later.
- Until the K-110 branch's commit "Let the primary source adopt a version at the same URL" is on
  main, a bill Open States wrote first can show each version twice after this adapter takes it
  over: Open States' row and this adapter's, at the same URL.
- A new measure gets one `sponsor.changed` event per sponsor from the shared committer, as for
  every source. A House resolution sponsored by all 124 members writes 124.
- Roll calls with member positions still come from Open States.
