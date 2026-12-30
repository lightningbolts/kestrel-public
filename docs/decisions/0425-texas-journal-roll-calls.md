# 0425 Read Texas roll calls from the House and Senate journals

- Date: 2026-12-01
- Task: K-354

## Context

The completeness audit of 2026-12-01 (production, read-only) found Texas 89R's live roll calls
incomplete in both chambers. All of them come from Open States, which reads the House and Senate
journals:

- **House:** 3,785 roll calls, 3,690 with casts, and 3,669 of those with `counts_match = false`.
  The House journal prints a record vote as "HB 491 was passed by (Record 561): 132 Yeas, 0 Nays,
  1 Present, not voting." followed by "Yeas —", "Nays —", "Present, not voting —", "Absent —",
  "Absent, Excused —" and "Absent, Excused, Committee Meeting —" lists. Open States' name
  splitter turns the labels into names: "Present, not voting — Mr. Speaker(C)" gives a cast
  "Present" beside the Speaker, and "Absent, Excused — ..." a cast "Absent"; every excused member
  is stored absent. So the casts hold one not-voting member more than the tally (decision 0337
  saw the same "Absent" and "Present" casts as unmatched names). Record 561 is stored as {yes 132,
  no 0, "not voting" 1} with casts {aye 132, absent 18, not_voting 2}; the journal prints 132
  yeas, the Speaker present and not voting, 8 absent and 9 excused.
- **Senate:** 2,413 roll calls, 862 (36%) with no casts. The Senate prints the yeas only when a
  senator voted nay: "Yeas 30, Nays 0." is followed by "Absent-excused: King." alone, and a vote
  marked "(Same as previous roll call)" prints no lists at all. Open States stores those without
  casts.

The journals are static HTML pages (`journals.house.texas.gov/HJRNL/89R/HTML/89RDAY50FINAL.HTM`,
`journals.senate.texas.gov/SJRNL/89R/HTML/89RSJ04-08-F.HTM`), free and keyless (decisions 0092,
0369). Neither host publishes a robots.txt: both answer `/robots.txt` with the journal app's HTML
page (decision 0230), so nothing disallows them. A missing journal is a real 404. Decision 0230
left journal votes to Open States because the journal app's search runs on an undocumented API;
the day pages themselves need no API.

Read in full on 2026-12-01 (89R, 81 House days and 89 Senate journals, at 1 request a second),
the parser below finds 4,083 House record votes, every one adding up to its tally, and 3,677
Senate roll calls, all but 3 adding up (the session's first two days, before the 31 senators
are sworn in and named).

## Decision

1. **A journal reader in the Texas adapter.** `adapters/tx_tlo/journals.py` parses a journal page
   (the standard library's HTML parser; each `div.textpara` is a paragraph, the `<title>` gives
   the date). Yeas are aye and Nays nay (rule 9), "Present, not voting" and "Present-not voting"
   not_voting, "Absent" absent, and every "Absent, Excused" or "Absent-excused" list excused.
   "(C)" marks the member in the chair: kept on the Speaker's title ("Mr. Speaker(C)", linked by
   decision 0337), dropped from a member's name. A House name keeps its initial ("Jones, J.").
2. **Counts as the journal prints them.** A House roll call's `reported_counts` are the tally's
   yeas, nays and present-not-voting (`{"aye": 132, "nay": 0, "not voting": 1}`); a Senate roll
   call's are its yeas and nays, and its present-not-voting when printed. Neither chamber prints
   how many members were absent or excused, so those are casts and never counts: no count is
   invented. House quorum calls ("a quorum was announced present (Record 4)") print no tally and
   are not votes.
3. **The Senate's unnamed yeas.** A Senate vote that lists no yeas gets one aye for each senator
   on the roster whom none of its lists names, only when that comes to exactly the printed yeas.
   The roster is the day's opening roll call ("the following Senators were present: ..." and its
   "Absent-excused:" list); for a journal that continues a legislative day after a recess, the
   first vote in it that names every senator; else the last roster the runner saw, kept in its
   cursor. A "(Same as previous roll call)" vote takes the previous roll call's casts when its
   yeas and nays are the same. Anything that does not add up keeps its counts and gets no casts
   (`count_failed`, the vote-sum check of spec section 12).
4. **Attach, never add.** `adapters/tx_tlo/journal.py` writes a roll call only onto a live vote of
   another source on the same day, in the same chamber, with the same ayes and nays: on the same
   bill, or, when none is on its bill, the day's one such vote when the journal also has one roll
   call with that tally (the House's local and consent calendar record vote names no bill). It
   keeps that vote's motion, kind, direction, threshold and result and goes through
   `commit_bill_votes` under its own raw source, `tx-tlo-journal`, which
   `precedence.ROLL_CALL_SOURCE` now names for Texas: the journal's row takes over Open States'
   copy (decision 0095), a copy held for the count check is released (decision 0025), no event
   is recorded, and Open States skips that roll call on later imports. A roll call with no
   matching vote is counted and left out; one whose names do not add up is not written, so the
   stored copy stays as it is rather than losing its casts.
5. **Only the journals that are needed, each fetched once.** A run reads the journals of the days
   whose live Texas floor roll calls of another source have no casts or fail the vote-sum check.
   A Senate journal is found by its date (`-F`, then the continuation `-F1`). A House journal is
   found by its legislative day number, so the cursor ('tx-tlo-journal', Texas) keeps, per
   session, the date of each House journal read; a run walks the day numbers past the last one
   known when a needed date is later than every known one (at most once a day, since the House
   posts a journal some days after it sits), and tries a day's continuation
   (`CFINAL`) for a date no day journal covers. A journal already stored is read back from the
   raw store, never fetched again; a 404 is remembered once its date is more than 14 days old.
   The cursor is this index, not a position, so the backfill and the daily run share it.
6. **Two ways to run it.** `python -m kestrel_ingest.adapters.tx_tlo.journal votes <session>
   --backfill [--chamber upper|lower] [--dry-run]` reads every day of the session that needs it
   as a `backfill` run (no events, no deliveries, rule 5); `--dry-run` fetches and parses and
   stores and writes nothing. Without `--backfill`, the daily run does the same for the watched
   sessions' roll calls of the last 30 days, as a `live` run that records no event either.

## Consequences

- Run against production, the 89R backfill should replace about 3,669 House copies whose casts
  failed the check and about 860 cast-less Senate copies with journal rows whose casts add up,
  and release their held alerts. It fetches about 81 House day pages, 7 House continuations and
  up to two pages per Senate day with such a roll call; a second run fetches nothing.
- The House's absent and excused members are now told apart (excused, not absent).
- Open States still loads every Texas roll call first; the journal only completes them. A roll
  call Open States never stored is not added.
- The shared name matcher reads a trailing "V." as a name suffix, so "Jones, V." and
  "Perez, V." (two House members) stay unlinked, as they are on Open States' copies today. That
  is the matcher's rule (`pipeline/legislators.SUFFIXES`), outside this task.
- The daily run needs a crontab line; the owner adds it (`infra/cron/crontab` is outside this
  task's files): `50 7 * * * ... python -m kestrel_ingest.adapters.tx_tlo.journal votes`.
