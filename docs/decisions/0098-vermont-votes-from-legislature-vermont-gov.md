# 0098 Vermont roll calls come from the General Assembly's own site

## Context

Open States holds 151 Vermont roll calls for the 2025-2026 biennium. The General Assembly's site
numbers 192, so about one in five is missing. Open States reads each roll call's member list
from `/bill/loadBillRollCallDetails/`, a path that legislature.vermont.gov's robots.txt
disallows. The same robots.txt asks for a `Crawl-delay` of 30 seconds. The site is free, needs
no key, and posts each roll call's summary the day it is taken. The House and Senate Journals,
which print every member's vote, follow within days. Decision 0092 approves such a source in
advance; this file names it.

## Decision

A new adapter, `kestrel_ingest.adapters.vt_legislature`, adds the votes. Open States still owns
the bills. The adapter reads only the bienniums from 2025-2026 on whose bills core holds; the
earlier ones stay with Open States. Special sessions are not read.

- **Pacing.** `PoliteClient` now honors a robots.txt `Crawl-delay` that is longer than its own
  interval: that host's requests are spaced by the delay, through the same file lock and shared
  pacing table as before (decision 0079). Every other host keeps one request a second. The
  adapter never requests the disallowed paths.
- **Summaries.** Each roll call has a numbered page, `/bill/roll-call/<year>/<n>`. The year is
  the biennium's second year. The page gives the bill, the date and time, the question, the
  totals (Total Yes, Total No, Total Absent), Pass or Fail, and a link to the journal page,
  such as `hj260529.pdf#page=17` with the label "HJ" or "SJ" for the chamber. The runner reads
  the pages in order from the first number it has not read. It stops after three numbers in a
  row are missing (HTTP 404) or fail. A failed number waits in the retry list. A roll call that
  names no bill, such as a Senate confirmation, is skipped.
- **Names.** The journal is read from `/Documents/<year>/Docs/JOURNAL/<hj|sj>YYMMDD.pdf`. The
  link's file is used when it has one. When the link is broken, the runner uses that day's
  journal for the chamber.
  - The House prints columns of "Surname of Town" under "Those who voted in the affirmative
    are:", "... in the negative are:", and "Those members absent with leave of the House and
    not voting are:". The parser reads each line's position from the PDF. It joins a town that
    wraps to an indented line, including one at the top of the next page.
  - The Senate prints sentences, such as "Those Senators who voted in the affirmative were:
    Baruth, Beck, ... White.".
  - The block used is the one nearest the linked page whose names add up to the summary's
    totals. With no page, it is the only block that adds up.
  - A presiding Speaker who does not vote is in none of the journal's lists, and the site's
    totals leave the Speaker out too, so the names and the totals match exactly.
  - When no block adds up, the roll call is stored with its totals and no casts, and the run
    reports it once. The same happens, without a report, when the journal is not posted yet.
    Later runs read the roll call again for up to 84 runs, a little over ten days at one run
    every three hours. The names then replace the totals-only row, because the stored payload
    is the journal rather than the summary page.
- **Votes.** `source_key` is `vt-legislature:<year>:<n>`. `reported_counts` is keyed by position
  (aye, nay, absent), so `counts_match` and `core.vote_tallies.casts_match` both check it. The
  date and time are the site's own, Eastern (rule 7). The result is the site's Pass or Fail.
- **Thresholds.** A veto override ("notwithstanding the Governor's refusal to approve") needs
  two-thirds of the members present (Vt. Const. ch. II, s. 11). Suspending the rules needs
  three-quarters in the House, which the journal prints as "3/4 of 132 votes - 99 Yeas -
  required", and two-thirds in the Senate. The schema has no three-quarters value, so a rule
  suspension is stored as `other`. Anything else needs a majority of those voting.
- **People.** `/people/loadAll/<year>/House` and `/Senate` list the members with the site's
  PersonID, last name, first name, and town. A House name matches the one member with that
  surname and town, using the printed initial when two share both ("Morgan, L. of Milton"). A
  Senate name matches the one senator with that surname. Matching compares letters only,
  because the journal's text has stray spaces ("V yhovsky"). The cast keeps the PersonID as
  `source_member_id`. It links to the one person whose core links include
  `/people/single/<year>/<PersonID>` and who served in that chamber on that day. A person
  matched by two casts on one roll call gets neither. Each pass links unlinked casts again
  through `link_casts_to`.
- **Runs.** The first run for each biennium is a backfill run: no events and no deliveries
  (rule 5). The cursor keeps the time it started, and a roll call taken before that time stays
  silent wherever it is first stored. Later runs are live and record `vote.recorded` through
  `commit_bill_votes` (rule 26). A failed roll call is retried for 12 runs before it is reported
  and dropped. A roll call whose bill core does not hold yet is retried for 84 runs. Cron runs
  the adapter every three hours on the worker server. A pass with nothing new makes four
  requests (robots.txt and three missing numbers), which take about two minutes.
- **One roll call, one row.** `precedence.ROLL_CALL_SOURCE` names `vt-legislature` as Vermont's
  roll call source, as decision 0095 does for Arkansas and Massachusetts. The adapter's row
  replaces an Open States copy with the same chamber, date, ayes, and nays, without a second
  `vote.recorded`. Open States then adds only the roll calls the adapter lacks.

## Consequence

A full backfill of a biennium reads about 200 summaries and about 100 journals. At 30 seconds a
request that takes about two and a half hours. Each journal is about 1 MB and is stored raw
(rule 3), about 100 MB in R2 for a biennium. The recorded fixtures drop the fonts and empty the
pages away from the recorded roll calls, keeping the page count so the `#page=` links still
hold. The recorder checks that the recorded roll calls parse the same. Vermont committee votes
are not published as roll calls, so Vermont has floor votes only. Votes arrive once the K-03 load writes Vermont's bills, which core does not hold yet.
The Open States Vermont scraper still requests the paths robots.txt disallows; that is outside
this adapter.
