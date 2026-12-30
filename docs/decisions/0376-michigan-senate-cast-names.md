# 0376 Michigan roll-call names that Open States ran together

- Date: 2026-11-30
- Task: K-301. Builds on decisions 0045 (patches to the pinned scrapers), 0161 (Michigan's votes
  stay with Open States), 0043 (the silent baseline), 0092 (free vote sources).

## Context

On 2026-11-30, production held 157 of 815 `mi-upper` roll calls (2024-12-03 to 2026-06-23) and
2 `mi-lower` roll calls (2024-12-13) whose casts were several members' names run together, as
one cast: "Albert Bellino Bumstead Daley", "Witwer Xiong Young" (540 casts). Every Michigan roll
call comes from Open States.

### Where the names are run together

Not in Kestrel. `openstates.source` copies `os.opencivicdata_personvote.voter_name` into
`name_raw` with only spaces collapsed, and the vote's counts from `os.opencivicdata_votecount`.
The fault is in the Open States Michigan scraper (`scrapers/mi/bills.py`, `parse_roll_call`):

- A Senate journal prints a row of a roll call's names as one line ("Albert Bellino Bumstead
  Daley"). The scraper split a line only on tabs or runs of spaces, so each row became one
  voter. It then dropped any "name" of five words or more as a stray sentence, so a row of five
  or more members vanished and a row of two to four stayed as one cast.
- **The counts came from the same wrong list.** The scraper sets each count to the number of
  "names" it parsed, so a stored count is the number of rows. The vote sums check (spec section
  12) compared rows with rows: it passed where no row was dropped and failed where one was.
  Neither said the roll call was right.

Upstream fixed this on 2026-10-13 (openstates-scrapers #5830, "MI: split Senate roll call names
(fused voters, wrong counts and results)"): a line is split on the members the same journal lists
at the start of the day ("Albert—present"), and a line that is not wholly member names is left
alone. Our pinned commit (`7760a72`, decision 0014) has it, and has since Kestrel's first
scraper image. So the run-together rows in production are rows the Open States servers scraped
before that fix and the November 2026 dump carried (decision 0004). Kestrel's own runner would rewrite
them, but its Michigan runs wait for the K-03 gate (`scheduled-all.sh`); whether the gate has
opened was not checked from here (no production access).

Measured on 2026-11-30 by running the scraper's own `parse_roll_call` on every Senate journal of
2025-2026 (632 roll calls) and of December 2024 (321), recorded once into a scratch directory at
one request per second, with the pinned lock file's lxml 5.3:

| Scraper | Roll calls with a run-together cast | Roll calls whose names differ from the printed Yeas or Nays |
| --- | --- | --- |
| Before #5830 | 381 of 953 (111 of 632 and 270 of 321, counting casts it stored) | 479 of 953 |
| Pinned `7760a72` | 2 of 953 | 11 of 953 |
| Pinned with this patch | 0 | 9 of 953 |

The two the pinned scraper still runs together are Senate roll calls 151 and 152 of June 23,
2026. That journal prints two members to a line in its opening list ("Damoose—present
Geiss—present"), and the scraper read only the first of each line, so Geiss and McMorrow were not
members and every row naming them stayed whole ("Geiss Greene Hertel"). The nine left are a
different fault: the journal lays a roll call out as a table and prints a header in the middle
of a row ("Nays—4" between "Cherry" and "Hoitenga"), so the text order puts a nay before its
header. The House journal of December 13, 2024 does the same with "In The Chair".

## Decision

1. **A patch, not a journal reader.** `infra/openstates/patches/mi-senate-vote-names.patch`
   changes only `scrapers/mi/bills.py`:
   - The opening list is read with every "Name—present", "—excused" or "—absent" on a line,
     a name of more than one word included ("McDonald Rivet").
   - A vote's counts are the totals the bill's history line prints ("ROLL CALL # 151 YEAS 20 NAYS
     15 EXCUSED 3 NOT VOTING 0"): yes, no, and other as excused plus not voting, the way the
     scraper files the Senate's excused and non-voting names. The number of names parsed is used
     only when the line prints no totals. A roll call read wrongly then fails the vote sums check,
     instead of passing with its own wrong counts, and its alert is held (decision 0025).
2. **No layout guessing.** The nine out-of-order roll calls are not fixed by assigning names
   by table position. They now fail the vote sums check, which is what the check is for. A
   journal reader (decision 0161's later task) can place them from the table if they matter.
3. **The split is the chamber's record.** A row is split only on the members that same journal
   prints as present, excused or absent that day, never on Kestrel's legislators or any roster
   outside the journal. A row with any word that is not such a member is left whole, and the
   check below then fails.
4. **Tests.** The image build applies the patches, then runs
   `infra/openstates/tests/check_mi_votes.py` on four recorded journals and four bill pages and
   fails if any roll call's names or counts differ from `expected.json` (the only place that may
   import Open States code, rule 22). `test_k301_mi_senate_cast_names.py` checks that file
   against each journal's printed totals and its opening member list, runs the casts through
   `openstates.source._vote` and `counts_match`, and checks that the image's copy of the fixtures
   is byte-identical. Unpatched, the image check fails on roll calls 151, 152 and 159.

## How production's 159 roll calls get corrected

No production write is part of this change.

- **2025-2026 (most of the 157 Senate roll calls).** Michigan's bills scraper reads every bill
  the session search lists, and each bill's every roll call, on every run. The first Michigan
  run after the K-03 gate opens is a baseline (decision 0043): it writes every bill as a backfill,
  with no events or deliveries. A corrected roll call has other aye or nay counts than the dump's
  copy, so it does not take over the dump's row by identity. It is written as a new vote under the
  live os id, and the dump's row, no longer published, gets `removed_at`. Where the counts happen
  to agree, the row is re-keyed and the upsert replaces its casts in the same statement. Later
  runs re-scrape the session every 6 hours in session. openstates-core updates a re-scraped vote
  in place, and the committer's upsert by source key replaces its casts and counts. Deploy this
  patch before that baseline, or roll calls 151 and 152 stay run together until the next run
  after the deploy (then silently: an updated vote is not news).
- **December 2024 (the rest of the Senate's and both House roll calls, session 2023-2024).**
  Scheduled runs scrape only the current session, so nothing re-reads them. Scraping
  `mi bills session=2023-2024` through `scheduled-run.sh` after the baseline would write each
  corrected roll call as a new vote in a live run, with a `vote.recorded` event for a 2024 vote,
  which rule 5 forbids. No command today reads one past session from the live os as a backfill
  (`openstates.backfill` reads only the dump). The owner decides between: a follow-up task that
  lets `live run` write a past-session scrape as a backfill; scraping 2023-2024 into the live os
  before Michigan's baseline, so the baseline writes both sessions silently; or a later monthly
  dump, if Open States has re-scraped 2023-2024 since its fix (it rarely re-scrapes a closed session).
- **Check after the baseline.** `select count(*) from core.vote_casts c join core.votes v on
  v.id = c.vote_id where v.chamber_id in ('mi-upper', 'mi-lower') and v.removed_at is null and
  c.person_id is null and c.name_raw ~ '^\S+( \S+){2,}$'` should fall to the December 2024 rows
  and the nine out-of-order roll calls should show `counts_match = false`.

## Consequences

- A Michigan roll call's counts are now the chamber's printed totals. Where the names agree, the
  vote passes the vote sums check. Where they do not, it is held, as for every other source.
- The scraper image build now runs one check and needs nothing from outside
  `infra/openstates/`. `infra/openstates/tests/mi_votes/` is a copy of
  `services/ingest/tests/fixtures/mi_votes/`, and a test keeps them equal.
- When `OPENSTATES_SCRAPERS_SHA` moves, the patch must still apply exactly (no fuzz), or the build
  fails. If upstream takes these changes, the patch is deleted.
