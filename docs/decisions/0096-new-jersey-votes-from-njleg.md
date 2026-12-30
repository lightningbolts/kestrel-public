# 0096 New Jersey roll calls come from the legislature's own vote files

## Context

Open States' last New Jersey roll call is from 2025-12-22. It lacks the 221st Legislature's last
day (January 12, 2026, about 150 roll calls a chamber) and everything after. Core holds the
221st Legislature's 6,482 bills (session `221`, bill types A, S, AR, SR, AJR, SJR, ACR, SCR) and
no bills of the 222nd yet. The legislature publishes every floor roll call on its own site. It
is free, needs no key, is rebuilt each morning (within a day), and robots.txt on both hosts
allows everything. Decision 0092 approves such a source in advance; this file names it.

## Decision

A new adapter, `kestrel_ingest.adapters.nj_njleg`, adds floor votes. Open States still owns the
bills. The adapter reads only the Legislatures whose bills core holds.

- **Files.** `https://pub.njleg.gov/votes/A<year>.zip` (Assembly) and `S<year>.zip` (Senate)
  hold a CSV row per member per roll call: bill, name, date, motion, and vote. Each pass fetches
  both chambers' zips for each year of an open Legislature so far. A zip whose SHA-256 matches
  the one the cursor holds, with no roll call waiting, writes nothing: it is not stored again or
  parsed. A Legislature is open in its two years and the January after them.
- **Votes.** The files give a date but no time and no roll call number, and a bill can have two
  roll calls on one motion in one day (A4071 was tabled twice on March 23, 2026). The file lists
  each roll call's members in a block, in the order taken, so the k-th time a member appears in
  a (bill, date, motion) group is the k-th roll call; the fixtures check this against the API's
  Sequence_Number. `source_key` is `nj-njleg:<session>:<A|S>:<date>:<bill>:<motion>:<k>`.
  Y is aye, N is nay (rule 9), A (abstain) is present, and an empty vote is not voting. The date
  is the legislature's own, Eastern (rule 7).
- **Printed totals.** The bill vote API
  (`https://www.njleg.state.nj.us/api/billDetail/sessionVotes/<bill>/<year>`) gives each floor
  roll call's counts. It serves the current Legislature only. While a Legislature is open, the
  runner fetches it once for each bill with a new roll call and stores the counts in
  `reported_counts`, so `counts_match` and `core.vote_tallies.casts_match` check the casts. A
  roll call the API does not list yet is retried; at the retry cap it is stored without printed
  totals. Older roll calls (the 221st's) have none: `reported_counts` is empty. Voice votes have
  no roll and are not stored.
- **Thresholds and results.** A bill or joint resolution passes, or passes again with the
  Governor's recommendations, with a majority of the members elected: 41 of 80 and 21 of 40
  (N.J. Const. art. IV, s. IV, par. 6; art. V, s. I, par. 14). A veto override needs two-thirds
  of the members elected: 54 and 27 (art. V, s. I, par. 14). The result comes from the ayes,
  because the files print none. The rules for other motions (table, amend, reconsider, suspend)
  and for simple and concurrent resolutions are the houses' own, so those are `other` with no
  result. The runner and the seed set the seat counts.
- **People.** The files print "Last, First M." and no member id or party. A cast keeps the
  printed name as `source_member_id` and links to the one person serving in that chamber that
  day with that surname (suffixes such as Jr. dropped), using the first name's initial, then the
  whole first name, when several share it (Ed and Gabriel Rodriguez). A person matched by two
  casts on one roll call gets neither. Each pass links unlinked casts again through
  `link_casts_to`, so a member the people import adds later gets their earlier votes.
- **One roll call, one row.** `precedence.ROLL_CALL_SOURCE` names `nj-njleg` as New Jersey's
  roll call source (decision 0095). When it stores a roll call Open States already holds on the
  same bill (same chamber, date, ayes, and nays), its row replaces Open States' without a second
  `vote.recorded`, and Open States then adds only the roll calls the feed lacks.
- **Runs.** The first run for each Legislature is a backfill run: no events and no deliveries
  (rule 5). The cursor keeps the time it started; a roll call from that day or earlier is
  history wherever it is first stored. Later runs are live and record `vote.recorded` through
  `commit_bill_votes` (rule 26). A roll call that fails waits in the retry list for 12 runs, and
  one whose bill core lacks for 84 runs (a week), without holding up the rest of its file. A
  fetch error on a zip is reported and leaves the cursor as it was, so the next run reads that
  file again. Cron runs the adapter every two hours on the worker server; a pass with nothing
  new makes two requests besides robots.txt.

## Consequence

The first run reads the 221st Legislature's four zips and replaces Open States' copies of its
roll calls with the feed's, which have casts but no printed totals; it adds the January 12,
2026 roll calls Open States lacks. The 222nd Legislature's votes arrive once the Open States
load writes its bills; until then the adapter has nothing to read for 2026-27. Committee votes
are published too (`CA<years>.zip`, `CS<years>.zip`), but `commit_bill_votes` writes no
committee, so they would be stored as floor votes; New Jersey has floor votes only for now.
Members who left before the people import (such as the 221st's departing members) are not in
core, so their casts stay unlinked. If the legislature reorders a day's roll calls in its files,
the k-th roll call of a group could change keys; the rows are a day's final record, so this is
not expected.
