# 0428 Utah and Florida House committee roll calls get their members

- Date: 2026-12-01
- Task: K-357. Builds on decisions 0014 (source precedence), 0167 (the Utah fast adapter), 0168
  (the Florida fast adapter), 0267 (casts linked by name), 0368 (stored pages read back), 0424
  (the Wisconsin committee records), and 0092/0369 (free sources).

## Context

The completeness audit of 2026-12-01 found every committee roll call of the current session
stored with counts and no member casts: Utah House 1,156 of 1,156 and Senate 981 of 981, Florida
House 1,006 of 1,006. Floor votes in both states have their casts. No decision says the gap is
intended: decision 0167 left Utah's casts out because floor positions are only on the disallowed
`svotes.jsp`, and decision 0168 listed Florida's committee votes as "not stored yet".

Checked on 2026-12-01 with the decision 0003 recording User-Agent, at each site's rate:

- **Utah.** `le.utah.gov/robots.txt` (`User-agent: *`, `Crawl-delay: 10`) still disallows
  `/DynaBill/svotes.jsp` and allows `/interim/`. The bill JSON's agenda list gives each committee
  meeting's minutes (`minutesURL`, `/interim/2026/html/00000767.htm`). The minutes print every
  motion with its tally and the members in three columns: "Sen. Brammer moved to pass HB0011 out
  favorably. The motion passed with a vote of 4-0-3. Yeas - 4, Nays - 0, Abs - 3", then "Sen. B.
  Brammer", "Sen. L. Escamilla", ... in their columns. Each agenda item is a numbered heading
  ("4.H.B. 11 Dyed Diesel Fuel Search Amendments"). The bill JSON records a committee's
  substitution as its own roll call ("House Comm - Substitute Recommendation", 8-0-0) beside the
  report ("House Comm - Favorable Recommendation", 8-0-0).
- **Florida.** `www.flhouse.gov/robots.txt` sets no Crawl-delay and does not disallow
  `/Sections/Committees/billvote.aspx`. The House bill page links each House committee roll call
  ("See Votes"). The vote page names the committee, the action, the meeting's date, every member's
  vote ("Voted Yes", "Voted No", "Did Not Vote"), and the totals (Yeas, Nays, Missed). A member who
  recorded a position after the roll call is printed "Did Not Vote (Y)" and counted as missed.
  The Florida Senate's committee votes already have names (Open States reads them).
- **Who holds the votes.** Utah's committee roll calls are the `ut-legislature` adapter's own
  (`2026GS/committee/<voteID>`). Florida's are Open States' counts-only copies, and they are of
  the 2026 Regular Session, which the Florida adapter does not read (it starts at the 2027 BillIds,
  decision 0168). The House site allows no bill list, so a 2026 bill's page is found only by its
  BillId.

## Decision

1. **Utah: the committee minutes.** When a bill JSON changes, the runner reads the minutes of each
   meeting where the bill has a committee roll call: the agenda list entry of the vote's committee
   on the vote's day. Minutes this source stored before are read back from the raw store (by the
   SHA-256 kept in the cursor, `minutes`); others are fetched at the 10-second Crawl-delay and
   stored raw with the bill, before parsing (rule 3). A minutes page that cannot be read leaves its
   roll calls without casts and drops the bill's validators, so its next check parses it again.
2. **Utah: which motion.** A motion belongs to the bills it names (the code "HJR001S01" or the
   citation "1st Sub. H.B. 47"), or to its agenda item's bill when it names none. The roll calls
   of one meeting are taken in the bill JSON's order. Each takes the next motion on the bill, after
   the one the last roll call took, with the same Yeas, Nays and Abs. A motion of the same type
   (substitute, amendment, or the report) is taken first, then any type. A roll call with no such
   motion keeps its counts only.
3. **Utah: the casts.** Yeas are aye, Nays nay, and Abs absent, the label the counts already use
   ("absent or not voting"). The names are printed without the title ("B. Brammer") and linked to
   members by name (decision 0267). Names that do not add up to the printed tally are left out and
   the vote fails the count check (spec section 15). Floor roll calls stay without casts:
   `svotes.jsp` is still disallowed.
4. **Florida: the committee vote pages.** Each bill commit also reads the House committee vote
   pages its page links. A page this source stored in the last 30 days is read back from the raw
   store, as floor vote pages are (decision 0368); a new one is fetched at 1 request a second and
   stored raw first. A page that cannot be read fails the bill, as a floor vote page does, so the
   bill is retried instead of losing a stored vote.
5. **Florida: the vote.** Source key `<bill key>/committee-vote/<VoteId>` (`2026/HB
   967/committee-vote/75262`), House chamber, dated the meeting's day, motion "<action>
   (<committee>)" ("Favorable (Intergovernmental Affairs Subcommittee)", as Open States words
   it), motion kind `committee`, threshold `majority_committee`, reported counts `yea`, `nay` and
   `not voting` (the Missed total), result fail for an Unfavorable action or when the yeas do not
   outnumber the nays. Voted Yes is aye, Voted No nay, Did Not Vote not voting. Casts that do not
   add up to the page's totals are left out and the vote fails the count check.
6. **Taking over.** `fl-flhouse` is Florida's primary source, so its named copy takes over Open
   States' counts-only copy with the same chamber, date, ayes and nays (decision 0014): that row is
   marked removed and points at the new one, and no second `vote.recorded` is written. Utah's
   roll calls are this source's own rows, so they gain casts in place, also with no event.
7. **The reloads.** Both are `backfill` runs (no events, no deliveries, rule 5):
   - `python -m kestrel_ingest.adapters.ut_legislature.live --fill-casts [--dry-run]` reads again,
     in full, every bill of the cursor's session with a `ut-legislature` committee roll call
     stored without casts, and the minutes it needs. It saves its progress every 25 bills and keeps
     the bills it read (`filled`), so a second fill reads nothing. About 2,100 roll calls on about
     1,000 bills and some 300 meetings: about 1,300 requests at 10 seconds, 3.6 hours.
   - `python -m kestrel_ingest.adapters.fl_flhouse.live --fill-casts [--dry-run]` walks the BillIds
     from `FILL_START` (82500, just before the 2026 Regular Session's first bills) to the frontier,
     and commits each bill whose page links House committee votes and that has a House roll call
     stored without casts, or that the adapter already holds (so a later live read does not
     announce the old committee votes of a 2027 bill). It saves its next id every 25 ids and marks
     itself done at the frontier, so a second fill reads nothing. About 2,000 pages and 1,000 vote
     pages at 1 request a second: under an hour.
   - `--dry-run` lists what the fill would read and fetches nothing. Each needs the adapter's
     first backfill to have finished.

## Consequence

- Every Utah committee roll call whose meeting has minutes with a matching motion gets its
  members, and every Florida House committee roll call a House bill page links gets its members.
  On the recorded fixtures, all 10 Utah committee roll calls (7 meetings) and all 3 Florida ones
  matched and add up.
- A Utah roll call whose meeting has no minutes yet keeps its counts only until the bill JSON
  changes (the `minutesURL` is added) or the sweep reads the bill again; the casts then come
  without an event.
- The Florida adapter now writes the 2026 bills that had counts-only committee votes, as their
  primary source: their bill fields, sponsors and floor roll calls are this adapter's from then
  on, with Open States as the backstop, as for the 2027 bills.
- Each Utah bill change costs one more 10-second request per new meeting; each Florida bill
  commit costs one more request per new committee vote.
- The Florida Senate's committee votes are unchanged (Open States stores them with names). The
  open task K-178 also asked for Florida committee votes; this decision covers its House half.
- After the merge, production needs, on the worker, under each adapter's lock and before its next
  live start: `--fill-casts --dry-run`, then `--fill-casts`, until it reports nothing left.
