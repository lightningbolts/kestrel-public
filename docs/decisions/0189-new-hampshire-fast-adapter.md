# 0189: The New Hampshire fast adapter on the General Court's dynamic data dump

- Task: K-138
- Date: 2026-11-27
- Builds on: decision 0149 (the NH row, section 1), 0151 (the K-138 row), 0150 (the fast adapter
  framework), 0014 (source precedence), 0043 (re-keyed roll calls), 0107 (session dates)
- Owner's approval: the owner approved the decision 0149 build order on 2026-11-26 and chose to
  build every adapter in parallel, one session per task.

## Context

New Hampshire comes from the Open States scraper, about 6 hours behind in session. The General
Court publishes keyless, pipe-delimited dumps of its own bill status database at
`gc.nh.gov/dynamicdatadump/`, documented in its "ODBC and Data Table Structure" notes. Decision
0151 found that `Docket.txt` carries roll call totals ("RC 305-12", "RC 24Y-0N") minutes after
a vote, while member positions reach `RollCallSummary.txt` and `RollCallHistory.txt` later (the
Senate's the next morning).

This task re-checked the source on 2026-11-27 (out of session) with the Kestrel User-Agent, 11
seconds apart, and recorded the fixtures once with `kestrel_ingest.adapters.nh_gencourt.record`.

- `robots.txt` blocks only AhrefsBot and sets `Crawl-delay: 11` for everyone else.
- Loading the index page regenerates every file: each file's Last-Modified moved to that second
  and its ETag changed, while its bytes stayed the same. Without an index load, a conditional
  GET of `Docket.txt` answered 304. The server does not gzip.
- File sizes: Docket 3.2 MB, RollCallHistory 5.0 MB, LSRs 437 KB, LsrSponsors 174 KB,
  RollCallSummary 69 KB, legislators 43 KB.

## Decision

### 1. The adapter

`kestrel_ingest.adapters.nh_gencourt` (source `nh-gencourt`), on the K-105 framework. It is the
primary source for New Hampshire in `fast/registry.py`, so `pipeline/precedence.py` names it.

### 2. What the files hold (checked against the recorded files)

Where a file differs from the General Court's notes, the parser follows the file:

- `Docket.txt` has seven columns: SessionYear, LSR, the time the clerk entered the row, the bill,
  the body (H or S), the text, and a last-edit time that the notes do not list. Rows are edited
  after entry, for example to add a journal page.
- `RollCallSummary.txt` has a 15th column, the Senate's entry time. Its 8th column is the House's
  "not voting" count but the Senate's count of members present. Its 9th column (excused) and the
  House "not voting" count do not always match the positions in `RollCallHistory.txt`; yeas and
  nays always do. Kestrel stores only `yea` and `nay` as the reported counts.
- `RollCallHistory.txt` joins `legislators.txt` by PersonID (its 5th column), not by the
  employee number. 14 PersonIDs in the 2026 file are former members no longer in
  `legislators.txt`; their casts are named "Member <PersonID>".
- `LSRs.txt` and the roll call files hold only the current year. The Docket holds both years.
- A file with a different number of columns raises `ShapeChanged`, and the run stops.

### 3. A poll

1. GET the index page. This regenerates the files. The page is a trigger, not data: it is not
   stored in R2, because its ASP.NET view state changes on every load and nothing parses it
   (rule 3 covers every payload that is parsed).
2. Conditional GETs of `Docket.txt` and `RollCallSummary.txt`. Because of step 1, the ETag
   changes on every poll, so a file counts as changed only when its SHA-256 differs from the
   one in the cursor. The conditional GET still saves the body whenever the index was not
   loaded in between.
3. When the Docket changed: `LSRs.txt`, `LsrSponsors.txt` and `legislators.txt`. When the
   summary changed: `RollCallHistory.txt` and `legislators.txt`.
4. The changed files go to R2 with their `ingest.raw_objects` rows. An unchanged file is read
   back from R2 by the key in the cursor (fetched again if it cannot be read).
5. Every bill of the current year is parsed. The cursor keeps a digest of each bill's last
   committed snapshot, and only bills whose digest changed go to the committer.

A quiet poll costs 3 requests (about 22 seconds at the crawl delay) and writes only the run log
(rule 4). A busy poll costs up to 7 requests, under 90 seconds. Cron starts the runner every 3
minutes under `flock`, so an action reaches `core.bill_events` within 5 minutes of the clerk
entering it. In session that is about 3.3 MB a poll, roughly 1 GB a day: the price of a file
that cannot be fetched in part.

### 4. Bill identity (rule 6)

The key is the Docket's SessionYear with the bill: `2026/HB1710`. This is how Open States keys
New Hampshire today (no numbering rule for `nh` in `openstates/numbering.py`, so its sessions
`2025` and `2026` each number their own bills), so both sources land on the same `core.bills`
row. A bill retained from 2025 carries SessionYear 2026 on all its rows, including its 2025
actions, so it is the 2026 bill here, as in Open States. Only the current year's bills are
read: the dump holds no titles for 2025 bills, and those bills are closed.

New Hampshire does not reuse a bill number within the biennium (no number in the recorded
Docket appears under two LSRs), so rule 6's two-year key would also work. Moving both sources to
a `2025-2026` session is a change to the Open States numbering and to stored bills, and is left
to the owner (section 9).

### 5. Action dates and classes

The clerk often enters a row days before or after the action and cites the day in its text. The
action's date (rule 7) is, in order:

- for a notice of a hearing, session or meeting to come: the day it was entered;
- for a row that cites a journal ("HJ 8", "SJ 12"): the day that journal's rows cite most, by
  year. A recess row ("In recess 06/04/2026") cites the day the recessed session began, so it
  does not count toward a journal's day;
- for a row that cites a day from 30 days before entry up to its last edit: that day;
- otherwise the day it was entered.

Open Civic Data classes come from the clerks' phrases: introduction and referral, committee
reports (Ought to Pass, Inexpedient to Legislate), floor passage and failure (only when the
motion is adopted, "MA"), amendments (AA, AF), concurrence, tabling and interim study
(deferral), the governor's signature and veto, a law without signature, and veto overrides.
Under House Rule 47, an Ought to Pass vote on a bill then referred to Finance or Ways and Means
is not passage, and neither is a Senate vote that refers the bill to Finance (Senate Rule 4-5).
A referral names its committee as `committee_ref` (decision 0118). Hearing notices stay actions
with no class; no hearing rows are written (Open States writes none for New Hampshire either).

### 6. Roll calls

A Docket row with "RC" makes a roll call with its yea and nay totals. The summary row with the
same chamber, bill, day and totals adds the House's vote time and the positions. A summary row
the Docket does not name becomes a roll call of its own. Each roll call's key is what both
files say: `2026/H/HB1369/20260819/305-12`. Either file may post first and the other joins the
same row, so a roll call is announced once (`vote.recorded`) and its positions arrive silently.
Positions that do not add up to the totals are left out and the vote waits for review
(`count_failed`); one 2026 Senate roll call (HB 1793, 5/14) does so in the recorded files.

### 7. First run

With no cursor, the run is a backfill: no events, no deliveries (rule 5). It saves its cursor
every 200 bills and stays a backfill until every bill is in, so a stopped first run resumes
silently. A bill that fails is logged, keeps its old digest, and is tried again next poll.

### 8. Freshness and cron

`ingest.freshness_targets` gets `nh-gencourt`, 5 minutes, in session only (migration
`k138_nh_gencourt` and `schema.sql`), and spec section 5 lists it. The runner creates the
jurisdiction and the year's session when Open States has not, leaving the dates to Open States.
The cron line is in `infra/cron/crontab`, commented out, and is not deployed until the owner
says so (decision 0149, section 1, rule 8).

### 9. For the owner

- **Daytime polling.** The Open States New Hampshire scraper warns "NH bans scraping between 6am
  and 9pm". No such rule was found: not in `robots.txt`, not on the dump page, and not in a web
  search. The General Court published these dumps to take scraper load off its site. A poll is
  3 to 7 requests at the stated crawl delay. Before turning the cron line on, the owner may want
  to ask the General Court (decision 0149, section 3).
- **A biennium key.** Whether to move New Hampshire bills to a `2025-2026` session for both
  sources (section 4).

## Consequences

- New Hampshire actions and roll call totals reach Kestrel within 5 minutes in session, instead
  of about 6 hours. Member positions follow when the roll call files carry them.
- Open States stays as the backstop. Once the fast adapter holds a bill, Open States only fills
  empty fields and adds actions and roll calls the fast adapter lacks (decision 0014). Its
  versions are still written.
- A Docket row whose text is edited after it was announced (a journal page added) becomes a new
  action and the old one is marked removed, as it was with Open States.
- Still needs a live run, which waits for the January 2027 session and the owner's word on cron:
  the 5-minute timing on the worker, how soon House positions reach the dump, and the first
  backfill of production.
