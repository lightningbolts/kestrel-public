# 0426 Count every Hawaii floor roll-call member from the roster

- Task: K-355
- Date: 2026-12-01
- Builds on: decision 0173 (the Hawaii fast adapter, section 3), 0014 (source precedence), 0025
  (held alerts), 0267 (casts linked by name), 0334 (roles whose start is not known), 0333
  (repeated casts)

## Context

The completeness audit of 2026-12-01 found three Hawaii gaps in the 2026 session:

- 1,107 of 4,784 Senate floor roll calls had no member casts. Decision 0173 stored a Senate floor
  vote with its counts and no casts on purpose, because the line ("Ayes, 24; Aye(s) with
  reservations: none . Noes, 0 (none). Excused, 1 (Senator(s) Gabbard).") names only the
  members who did not vote a plain aye.
- 1,099 House roll calls failed the count check, for example reported
  `{yes 48, no 1, "not voting" 2}` with casts `{aye 1, nay 1, not_voting 2}`. These are Open
  States rows (the `yes`/`not voting` labels are its own; this adapter writes `aye`/`excused`).
  Decision 0173 stored no House floor vote, because the House line prints no aye count at all
  ("with Representative(s) Alcos, Cochran, Garcia voting aye with reservations;
  Representative(s) Pierick voting no (1) and Representative(s) Garrett, Quinlan excused (2)"),
  so the Open States copy, which takes the ayes as 51 seats less the named members and names
  only the exceptions, was the only one.
- 44 current House members against 51 seats.

Both chambers list members "by exception": every member seated that day and not named voted
aye. Turning a line into casts needs the roster on the vote date.

The Legislature's member list (`legislators.aspx?chamber=H`, read 2026-12-01) shows only the
current session's members: 52 cards for 51 seats, Daniel Holt's "Term of Office Ended:
02/13/2026" and Daisy Hartsfield's "Appointed 01/12/2026", but no appointment date for Cov
Ratcliffe, who took Holt's District 28 seat in April 2026 (his member page says only "Appointed
by Governor Green in April 2026"). It cannot say who sat on a 2025 date (Gene Ward, named on
2025 lines, is not on it). The 2026 session was moved to the site's Archives on 2026-11-30, so
the live measure pages for 2026 now answer with an archive notice.

## Decision

1. **The roster is Kestrel's own.** `adapters/hi_capitol/roster.py` reads every role in `hi-lower`
   and `hi-upper` from `core.person_roles`, with the seated-on-date rule the cast name matcher
   uses (a role with `start_known` false also counts before its stored start, back to the end of
   the member's earlier role, decision 0334). It covers 2025 and 2026, keeps person ids, and
   gives district codes.
2. **A floor line becomes casts only when the roster and the line agree.**
   - every printed name (ayes with reservations, noes, excused) is exactly one seated member,
     and no member twice;
   - the printed no and excused counts equal the names under them;
   - Senate: the seated members not named, plus the ayes with reservations, equal the printed
     ayes;
   - House (no printed aye count): the seated members plus the seats the roster shows vacant
     equal `core.chambers.seats` (51). A seat is shown vacant on a date when a role in its
     district ended on or before the date, another starts after it, and no one sits there.
     District 28 from 2026-02-13 to 2026-04-14 is one. Any other shortfall fails the check.
   When they agree, each named member keeps the name as printed and their position (an aye with
   reservations is an aye, spec section 15), and every other seated member gets an aye cast under
   the family name Hawaii prints ("Lee, M." when two seated members share it). Every cast carries
   its person id. The House vote's aye count is the number of those ayes. Its counts are
   `{aye, nay, excused}`, like the committee votes.
3. **When they disagree, nothing is guessed.** A Senate floor vote keeps its printed counts and no
   casts, as before. A House floor line stays an action only, as before. A missing or misdated
   member in the people load therefore never produces wrong casts. It leaves the vote as it was.
4. **House floor votes are stored now** (source key `...:H:floor:<n>`, motion kind `passage` when
   the motion is a reading, else `other`; `pass` when the motion starts "Passed", "Report
   adopted" or "Adopted"). A new one in a live run announces `vote.recorded` like any roll call.
   When an Open States copy has the same ayes and nays, the committer replaces it as before
   (decision 0014).
5. **The reload.** `python -m kestrel_ingest.adapters.hi_capitol.reload --year 2026` is one
   `backfill` run (no events, no deliveries, rule 5). For each bill `hi-capitol` holds in the
   session, it reads the newest stored measure page back from the raw store, checks its SHA-256
   (rule 3), parses it with the roster, and commits it against that same raw object. An
   unchanged bill writes nothing (rule 4), so a second reload changes nothing. Only a bill with
   no readable stored page is fetched again (`--no-fetch` skips them). For 2026 that fetch now
   gets the archive notice and is reported as not a measure. `--dry-run` parses, writes nothing,
   and prints the floor lines filled and unfilled per chamber.
6. **Open States copies the committer cannot match stay.** The committer pairs a secondary's
   roll call with the primary's by chamber, date, ayes and nays (decision 0014). Two kinds of
   Open States copy have other ayes, so they stay next to the `hi-capitol` vote:
   - a House floor vote taken during a vacancy. Open States counts 51 seats, so it has 48 ayes
     where 47 members voted aye.
   - a committee vote whose printed aye count left out the ayes with reservations (`yes 4`
     against five aye names).
   Only `pipeline/commit.py` writes bill tables (rule 2, decision 0008, `test_single_writer`),
   so the reload does not remove them itself. Pairing them belongs in the committer.

## Consequence

- In the recorded 2026 pages, all 17 floor lines of 2026 (House and Senate) get one cast per
  seated member, and every one adds up. Lines from 2025 that name a member the roster lacks on
  that date (Ward) stay as before.
- Production depends on `core.person_roles` for Hawaii being right on each vote date. If seven
  sitting representatives are missing (the audit's 44 of 51), the House check fails for each
  vote they would be in, and those lines stay unfilled. The reload's dry run counts them.
  openstates/people (2026-11-26) and the Legislature's list both show all 51 seats filled, so
  the gap is in what Kestrel loaded, not real vacancies.
- Open States House copies from a vacancy, and committee copies that left out reservations,
  stay in production with `counts_match` false until the committer pairs a Hawaii copy by its
  nays and absences. The full `hi-capitol` roll call sits beside each one.
- The live adapter reads the roster once per run, one query, only when a measure is read.
