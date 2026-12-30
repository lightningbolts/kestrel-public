# 0259 Connecticut fast adapter

- Date: 2026-11-27
- Task: K-146
- Builds on: decisions 0149 (section 1, the adapter checklist), 0150 (the fast-adapter
  framework and FTP fetcher), 0151 (CT is hourly), 0014 (source precedence), 0092 (free official
  sources)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter
in parallel, one session each; this is the Connecticut one. Connecticut bills come today from the
Open States scraper, about every 6 hours. That scraper reads the same anonymous FTP files this
adapter reads.

The Connecticut General Assembly (CGA) publishes its bill database on `ftp.cga.ct.gov`, with no
key and no account. It is the legislature's own record, so it is approved in advance under
decision 0092 and rule 1. Read on 2026-11-27 (the recording in
`services/ingest/tests/fixtures/ct_cga/`):

- `/pub/data/` holds `bill_info.csv` (1,283 bills of 2026), `bill_history.csv` (11,614 actions:
  `act_desc`, a date with no time, two qualifiers and `sort_order`; no chamber), `committee.csv`,
  `introducer.csv` and `LegislatorDatabase.csv`. Every file is rewritten on the hour, even on a
  holiday, with the same bytes when nothing changed (decision 0151). The stray `.zip.tmp*` files
  and the stale `.zip` files are not read.
- `/<year>/tob/{h,s}/pdf/` holds one PDF per bill text (`2026HB-05467-R01-HB.PDF`), and
  `/<year>/vote/{h,s}/pdf/` one PDF per floor roll call (`2026HV-00093-R00HB05467-HV.PDF`). Two
  roll call files can share a number (House roll call 3 covered SJ 11 and SJ 18 on the consent
  calendar).
- The server (Microsoft FTP) answers MDTM (in UTC) and NLST, and has no robots file.
  `www.cga.ct.gov`'s robots.txt disallows `/asp/cgabillstatus/`, which this adapter never reads.
- A roll call PDF prints the bill, the roll call number, the date (no year), the time, the
  counts (total, necessary, yea, nay, absent and not voting), and a Y, N or X before each name. It
  names no motion, only the bill's status line ("AS AMENDED"). All eight recorded PDFs add up.

## Decision

1. **`kestrel_ingest.adapters.ct_cga`** is the Connecticut fast adapter (`ct-cga`), the primary
   source for Connecticut in `fast/registry.py`. Open States keeps running as the backstop
   (decision 0014).
2. **One FTP login per run** (`FtpClient.open`, the K-110 `FtpSession`, cherry-picked unchanged so
   either pull request can merge first). Each run sends an MDTM for each of the five files and
   transfers only a file whose time moved. Because the CGA rewrites every file each hour, a file
   whose bytes match the last stored copy is read but not stored (rule 4). Changed files, and the
   two bill text listings, are stored raw in one raw object before parsing (rule 3).
3. **Every bill is parsed whole from the files** and committed only when its snapshot hash moved
   since the cursor's. A failed bill is logged, and the next run reads the files again.
4. **Same action text and chamber as Open States.** An action's hash covers its date, chamber
   and text (rule 8), so the parser builds both the way Open States's output shows them: the
   committee's name after a referral (`REF. TO JOINT COMM. ON Commerce`), the first qualifier after
   other actions (`FILE NO. 332`), and the chamber carried from the bill's origin and switched
   after each chamber's passage. The primary then takes over Open States's rows with no second
   alert. The cost: the House's concurrence line after a Senate passage ("ON CONSENT CALENDAR /IN
   CONCURRENCE") and the actions after it carry the House chamber even when the Senate took them,
   as Open States has them. The action classes are this adapter's own patterns (rule 22). "PUBLIC
   ACT 26-135" is not `became-law`: the CGA numbers the act before the Governor signs.
5. **Sponsors and versions are written too.** A secondary source adds neither (decision 0057), so
   once `ct-cga` is primary, Open States would stop adding Connecticut's sponsors and texts. The
   introducers come from `introducer.csv`, named from `LegislatorDatabase.csv` by district
   (`016` is House district 16, `S03` Senate district 3), from `committee.csv` for a committee,
   and "Governor" for `GOV`. The roster is the current one, so a member who left mid-session is
   named by the district's current member. Text versions are keyed `R01|` with the PDF's URL, as
   Open States keys the same files, so the primary takes those rows over by URL.
6. **Roll calls go under their own source, `ct-cga-votes`,** written with `commit_bill_votes`,
   as the Congress roll calls are (`us-votes`). A bill snapshot carries no votes, and committing it
   under the same source would remove the roll calls that source wrote. New PDFs join a queue; a
   run reads up to 120. Y is stored as aye, N as nay and X as not voting (rule 9). Casts that do
   not add up to the printed counts are left out and the vote fails the count check (section 6).
   The motion is "House roll call 93: AS AMENDED" with motion kind `other`, since the PDF names
   no motion; the result is pass when the yeas reach the printed "necessary" number. A roll call
   whose bill is not stored yet is retried for up to 48 runs.
7. **First run.** With no cursor the run is a backfill: no events and no deliveries (rule 5). A
   roll call dated before the backfill day writes no event wherever it is first stored, and the
   runner keeps running on every start while the roll call queue is not empty.
8. **A file caught mid-write is not committed.** If `bill_history.csv` has more than 5 fewer rows
   for a session year than last time, the run logs it and commits nothing, and the next start
   reads the files again, so a half-written file never removes actions.
9. **A new year's session** is created in `core.sessions` (`2027`, kind `regular`, numbering) when
   the files name one Open States has not loaded yet; Open States fills its dates.
10. **Freshness: 1 hour in session** (decision 0151), by migration `k146_ct_cga`, `schema.sql`
    and spec section 5. Cron starts the runner at 5 and 15 minutes past the hour: the second
    start catches a late rewrite and costs five MDTMs when there is none. The line is in
    `infra/cron/crontab`, commented out until the owner turns it on (decision 0149, section 1).
11. **Not built in this task:** committee links on actions (the CGA's committee codes are not
    matched to `core.committees`), linking roll call casts to `core.people`, committee votes, and
    the CGA Bill Tracking email alerts (K-157).

## Consequences

- A Connecticut action reaches `core.bill_events` at most about 6 minutes after the CGA's hourly
  rewrite, and a roll call within the same run once its PDF is posted, instead of up to 6 hours.
- What waits for a live run in session (January 2027): the posting lag between a floor action
  and the next hourly file; that Open States's stored Connecticut actions hash the same as this
  adapter's (checked here only against Open States's documented output, not its stored rows);
  and the first backfill's run time (about 750 roll call PDFs at one command a second, over about
  seven runs).
- Open States keeps writing Connecticut as a secondary: it fills only empty bill fields and adds
  actions and roll calls the adapter lacks.
