# 0095 Massachusetts roll calls come from the General Court's own site

## Context

Open States holds 373 Massachusetts roll calls for 37,543 bills in the 2025-26 dump, about one
for every hundred bills. The General Court publishes every floor roll call on malegislature.gov.
It is free, needs no key, posts each roll call the day it is taken, and its robots.txt disallows
nothing. Decision 0092 approves such a source in advance; this file names it.

## Decision

A new adapter, `kestrel_ingest.adapters.ma_malegislature`, adds the votes. Open States still owns
the bills. The adapter reads only the General Courts whose bills core holds.

- **House.** Each roll call is a numbered PDF, `/RollCall/<court>/HouseRollCall<n>.pdf`, which
  prints the bill, the motion, the date and time, the counts, and each member's mark and
  surname. The House API's roll call list returns errors, so the runner reads the PDFs in order
  from the first number it has not read. It stops after three missing numbers in a row. Y is
  aye, N is nay, X is not voting, and P is present (rule 9). A name marked `*` was recorded
  after the roll call closed, and the printed counts include it, so it counts too.
- **Senate.** The API lists the court's roll calls. The detail for each one gives the Yeas,
  Nays, and Absent members by member code, but no bill, motion, or date. Its PDF names the bill
  and the motion. The bill's roll call page (`/Bills/<court>/<bill>/RollCall`) gives the date,
  the motion, and the status, such as "Prevailed Yea - 35 Nay - 4". Absent is stored as not
  voting. The Senate prints no time of day, so `voted_at` is empty.
- **Votes.** `source_key` is `ma-malegislature:<court>:<House|Senate>:<n>`. `reported_counts` is
  keyed by position, so `counts_match` and `core.vote_tallies.casts_match` both check it. The
  date is the General Court's own, Eastern (rule 7). A roll call that names no bill, such as the
  Senate's election of its President, is skipped.
- **Results and thresholds.** The House PDF prints no outcome, so the result comes from the
  counts. The Senate's comes from the status. Two-thirds of those present and voting are needed
  for: a veto override ("notwithstanding the objections of the Governor", Mass. Const. pt. 2,
  c. 1, s. 1, art. 2), an emergency preamble (amend. art. 48), a state loan (amend. art. 62),
  and a taking of protected land (amend. art. 97). The Senate marks these "(2/3)". Anything else
  needs a majority of those voting.
- **People.** A Senate cast keeps its member code as `source_member_id` and links to the one
  person whose links include `/Legislators/Profile/<code>` and who served in the Senate on that
  day. A House cast keeps the printed name. It links to the one representative serving that day
  with that family name, using the printed initial when several share it ("Moran, F."). "Mr.
  Speaker" links to the Speaker named on the House leadership page, for the current court only.
  A person matched by two casts on one roll call gets neither cast. Each pass links unlinked
  casts again, through `link_casts_to` in the committer, so a member the people import adds
  later gets their earlier votes.
- **Runs.** The first run for each court is a backfill run: no events and no deliveries
  (rule 5). The cursor keeps the time it started. A roll call taken before that time stays
  silent wherever it is first stored. A Senate roll call has only a date, so one from the
  backfill's own day counts as history. Later runs are live and record `vote.recorded` through
  `commit_bill_votes` (rule 26). A failed roll call is retried for 12 runs before it is
  reported and dropped. A roll call whose bill core does not hold yet is retried for 84 runs, a
  week, so the Open States load can catch up. A House fetch that fails counts as a miss, so a
  run of failures (an outage) ends the House scan and the Senate still runs; the failed numbers
  wait in the retry list. Cron runs the adapter hourly on the worker server. A pass with nothing
  new makes five requests.
- **One roll call, one row.** `precedence.ROLL_CALL_SOURCE` names the legislature's own feed as
  the roll call source for Massachusetts (and Arkansas, decision 0094). When the feed stores a
  roll call that another source already holds on the same bill (same chamber, date, ayes, and
  nays), the feed's row replaces the other one without a second `vote.recorded`, as a primary
  source does in decision 0014. Open States then adds only the roll calls the feed lacks. The
  retired row keeps its id and key and points at its replacement through `core.votes.replaced_by`
  (migration 0021): an old link to its vote page redirects to the new row, and the People feed and
  alert matching follow the pointer, because the first event still names the retired key.

## Consequence

Each Senate PDF is about 1.3 MB, mostly embedded fonts, and is stored raw (rule 3). That comes
to about 300 MB in R2 for a full court. The recorded fixtures drop the fonts to meet the 1 MB
file limit, and the recorder checks that the extracted text is unchanged. Committee votes are
not published as roll calls, so Massachusetts has floor votes only. A House name that matches
no one, or several people, stays unlinked until the people data can tell them apart. The 194th
court's votes arrive once the K-03 load writes its bills. Two different roll calls on one bill,
in one chamber, on one day, with the same ayes and nays would be taken for one; that is rare,
and the feed's own copies are never merged with each other.
