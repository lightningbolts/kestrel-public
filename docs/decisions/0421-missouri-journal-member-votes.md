# 0421 Read Missouri member votes from the House and Senate journals

## Context

Missouri's 2026 session holds 1,478 roll calls from Open States (1,379 House, 99 Senate) with
counts and no member casts, so the district map says "Floor roll calls are stored, but not how
each member voted." The Missouri adapter (K-126) writes no roll calls: the House bill XML gives
totals only (`<RollCall><TotalYes>`), and the adapter assumed Open States read the names from the
journals. It does not. The journals do print them: the House journal (`documents.house.mo.gov/
BillTracking/bills261/jrnpdf/jrnNNN.pdf`, one PDF per legislative day, linked from each roll call
in the bill XML) and the Senate journal (`www.senate.mo.gov/journallist/?SelectedYear=<year>`,
which links each day's PDF). Both hosts' `robots.txt` allow them; both are free and keyless
(decisions 0092, 0369).

## Decision

1. **A journal reader beside the bill adapter.** `adapters/mo_legislature/journals.py` parses a
   journal PDF (pypdf, already a dependency) into its floor roll calls: each one follows a
   sentence ending "by the following vote:" and prints one block per position with the printed
   count. AYES/YEAS are aye, NOES/NAYS nay (rule 9), PRESENT present, ABSENT WITH LEAVE excused,
   ABSENT absent, "Excused from voting" not voting; vacancies are seats and are neither counted
   nor cast. A House name printed with its district ("Jones 12") is stored as "Jones (12)", the
   form the shared matcher narrows by district; a name the PDF text split in one roll call
   ("Mc Gaugh") takes the journal's usual spelling. The House committee reports ("Ayes (8): ...")
   are not floor votes and are left out.
2. **The bill is read from the motion.** The last bill the motion sentence names ("SS for SCS for
   HCS for HB 2002" is HB 2002; "HCS HBs 1768 & 2060" is HB 1768); a motion naming none (an
   amendment, "Which motion was defeated") is on the last bill named since the roll call before,
   else on that roll call's bill. A roll call on the journal's approval has no bill.
3. **Attach, never add.** A roll call is written only when a live vote of another source on the
   same bill, in the same chamber, on the journal's day, with the same ayes and nays and no casts
   exists. The roll call keeps that vote's motion, kind, direction, threshold and result; it adds
   the journal's counts and the casts. It goes through `commit_bill_votes` under its own raw
   source, `mo-legislature-journal`, which `precedence.ROLL_CALL_SOURCE` names for Missouri, so
   the journal's row takes over Open States' copy (decision 0095): the copy is retired with
   `replaced_by` pointing at it, no event is recorded, and Open States skips that roll call on
   later imports. A row of its own, rather than casts inserted under Open States' row, because
   an Open States re-import upserts its vote and deletes the vote's casts (decision 0106); the
   take-over is the path that survives it, as Iowa's journals do (decision 0162). There is
   still one live vote per roll call. A roll call with no matching vote is counted and left out,
   so a wrong bill guess attaches nothing.
4. **The vote-sum check.** Names that do not add up to a printed count keep the counts, get no
   casts, and mark the vote `counts_match = false` (spec section 12); no cast is invented.
5. **Runs.** `python -m kestrel_ingest.adapters.mo_legislature.journal votes [<year>]` is the
   daily run (crontab, 07:35): the House journals from its cursor's next day number until the
   House serves its error page, and the Senate journals its list adds; a journal with a roll
   call still waiting for its vote is read again for 7 days after its day. A House fetch that
   fails stops the House for that run without moving the cursor; a journal the parser cannot
   read is an error in the run log and is passed over (a backfill reads it again once the parser
   is fixed). With no cursor the run is a backfill. `votes <year> --backfill [--from-day N]` reads every journal of the year as
   a backfill run and never touches the cursor. Each PDF is stored raw before parsing (rule 3)
   and fetched once per run for all its roll calls; bytes already stored are not stored again
   (rule 4), so a second run writes nothing. Neither run records events: every attached roll
   call was announced by its first source.

## Consequence

- Missouri floor roll calls get member casts linked to members by the shared name matcher, so
  the district map can score both chambers.
- The source line for these votes reads `mo-legislature-journal` until the web app's source
  names (`apps/web/lib/sources.ts`) give it a name; that wording is the prose writer's.
- Committee roll calls printed only in the House committee reports, and roll calls Open States
  never stored, stay without casts.
