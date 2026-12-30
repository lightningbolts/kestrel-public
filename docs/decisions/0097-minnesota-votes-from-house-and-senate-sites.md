# 0097 Minnesota roll calls come from the House and Senate sites

## Context

Open States holds 428 Minnesota roll calls for 10,641 bills in the 2025-26 dump. The House
publishes every floor roll call on house.mn.gov, and the Senate prints its roll calls in the
daily journal on mnsenate.gov. Both are free and need no key. house.mn.gov's robots.txt
disallows only `/Fiscal2/`, and it sets no Crawl-delay. mnsenate.gov has no robots.txt (404).
Decision 0092 approves such a source in advance; this file names it.

## Decision

A new adapter, `kestrel_ingest.adapters.mn_legislature`, adds the votes for both chambers under
one source, `mn-legislature`. Open States still owns the bills. The adapter reads only the
sessions whose bills core holds, by their Open States identifiers (`2025-2026`, `2025s1`).

- **House.** `/Votes/Summary` lists the sessions with their keys (302 is 2025-2026, 304 the 2025
  special session). The vote list for a session loads by `POST /Votes/GetVoteSummary` with
  `{"SessionKey": <key>, "sortOption": "Date"}` and gives one row for each bill and day with a
  recorded vote, House and Senate files alike. `PoliteClient.post` makes that request with the
  same robots.txt check, User-Agent, and pacing as a GET. A bill's vote page,
  `/votes/Details?BillNumber=HF0124&SessionKey=302`, lists its House roll calls oldest first
  with the question, the amendment, the yeas and nays, and the members who voted each way. The
  page lists no one who did not vote.
- **Senate.** The journal list, `/journals/journal_list.php`, links each day's journal PDF under
  a heading that names its session. Only the current biennium is listed; older journals are not
  read. pypdf's text ends each printed line with a zero-width space, so splitting on it gives
  one item per name even where a line holds several, and page headers are dropped as whole
  items. A roll call is "The roll was called, and there were yeas N and nays M, as follows:"
  followed by the names. Rule 40 proxy statements are skipped. The bill is the last one the
  text before the roll call takes up; a question on a resolution, a confirmation, an
  appointment, or an election names no bill and is not stored. Across 16 sample journals, 129
  of 129 roll calls read names that equal the printed counts. When the names do not add up, the
  roll call is stored with its counts and no casts, and the run reports it as partial. No name is
  guessed. Such a vote is stored as failing the count check (`counts_match` false), so its alerts
  wait for review as section 15 requires, and a later posting whose names add up releases them.
- **Keys.** A House vote's `source_key` is
  `mn-legislature:house:<session>:<bill>:<yyyymmdd>:<n>`, where n is its place among the bill's
  House roll calls that day. A Senate vote's is
  `mn-legislature:senate:<session>:<journal>:<bill>:<n>`, where the journal is the file name
  (`20250410020`) and n is the roll call's place among the journal's roll calls on that bill.
  Keying Senate votes by journal page was considered; neither key uses the page, because the
  Senate compiles a permanent journal at the end of the year and posts the daily files again
  (the April 10, 2025, file was last changed in November), and pages can move. A journal posted again with new bytes
  rewrites its votes in place under the same keys, with no new event.
- **Votes.** Positions are aye and nay (rule 9), and `reported_counts` is keyed by position, so
  `counts_match` checks it. The date is the legislature's own, Central (rule 7). A Senate vote's
  date is the journal's day. Neither site prints a time.
- **Results and thresholds.** Passage and repassage need a majority of the members elected: 68
  of 134 in the House, 34 of 67 in the Senate (Minn. Const. art. IV, s. 22). Passage of a bill
  whose title in core authorizes "the sale and issuance of state bonds" needs three fifths of the
  members, 81 and 41 (art. XI, s. 5(a)); state appropriation bonds are not public debt under that
  section and keep the majority. A veto override
  needs two-thirds of the members (art. IV, s. 23). Suspending the rules or declaring an urgency
  needs a supermajority set by each chamber's rules, stored as `other`. Anything else needs a
  majority of those voting. The House page prints no outcome, so its result comes from the
  counts and the seats. The Senate's comes from the sentence after the roll call ("So the bill
  passed", "The motion did not prevail"), or from the counts when that sentence says nothing.
  The runner sets `core.chambers.seats` for `mn-lower` (134) and `mn-upper` (67) when empty.
- **People.** A cast keeps its printed name as `source_member_id`. It links to the one member
  serving in that chamber on that day whose family name is the printed surname, using the
  printed initial when several share it ("Lee, F."). Two-word surnames (Maye Quade, Johnson
  Stewart) are one name. A person matched by two casts on one roll call gets neither. Patti and
  Paul Anderson are printed "Anderson, P. E." and "Anderson, P. H.", and both are P., so their
  casts stay unlinked. Each pass links unlinked casts again through `link_casts_to`, so a member
  the people import adds later gets their earlier votes.
- **Runs.** The first run for each session is a backfill run: no events and no deliveries
  (rule 5). The cursor keeps the time it started, and a roll call from on or before that day
  stays silent wherever it is first stored. Later runs are live and record `vote.recorded`
  through `commit_bill_votes` (rule 26). A House bill page is read again when the list shows a
  new vote day for it, and once more on a later day while its last vote is from yesterday or
  today. A journal is read when it first appears, and once a day while it is three days old or
  less. A page that fails is retried for 12 passes before it is reported and dropped. A page
  with a roll call whose bill core does not hold yet is retried once a day for 7 days, so the
  Open States load can catch up. Neither site needs a sequential scan, so a fetch error never
  advances a cursor: the failed page waits in the retry list and the rest of the pass runs.
  Cron runs the adapter hourly on the worker server. A pass with nothing new makes three
  requests per session.
- **One roll call, one row.** `precedence.ROLL_CALL_SOURCE` names `mn-legislature` as the roll
  call source for Minnesota (decision 0095). When the adapter stores a roll call that Open
  States already holds on the same bill (same chamber, date, ayes, and nays), its row replaces
  the Open States copy without a second `vote.recorded`, and Open States then adds only the roll
  calls the adapter lacks. This pull request carries the commit that added
  `ROLL_CALL_SOURCE`, because pull request 116 merged without it.

## Consequence

Votes are close to real time but not instant. The House vote pages carry a roll call the day
it is taken. The Senate prints its roll calls only in the journal, which is posted after the
day's session, usually by the next day, so Senate votes can arrive up to a day late. Journals
run from 1 MB to 12 MB and are stored raw (rule 3); a recent journal is fetched again for three
days. The recorded fixtures keep only the pages near each roll call and drop the fonts, and the
recorder checks that the roll calls read the same. Committee votes are not published as roll
calls, so Minnesota has floor votes only. Senate roll calls that name no bill (resolutions,
confirmations) are not stored, since every stored vote belongs to a bill. Older bienniums are
not read: the Senate lists only the current one. Core holds no Minnesota sessions or bills yet,
so the adapter does nothing until the Open States load writes them. If a re-posted journal
gains or loses a roll call on a bill before others on the same bill, the later ones' places
shift and their keys change; the old rows stay until removed by hand. Roll calls on other bills
keep their keys.
