# 0688 Read each normalizer lookup once per run, and only the rows it needs

- Date: 2026-12-09
- Task: K-707
- Builds on: decision 0687 (read-efficiency rules, K-706), decisions 0308, 0364, 0410, 0333

## Context

On 2026-12-09 kestrel.joinclick.co was down for about 9 hours. The production database ran out of
its disk read budget, and the same reads used 247 of the 250 GB monthly egress. Production
`pg_stat_statements` since 2026-11-28 showed five normalizer reads that fetch the same rows again
and again ("rows" is rows sent to the client, which is egress; "pages" is 8 KB disk pages read):

| Query | Calls | Rows | Seconds | Pages |
| --- | ---: | ---: | ---: | ---: |
| `congress/live.py` people map (`bioguide_id is not null`) | 4,332 | 54,608,446 | | |
| `committee_refs.LOAD_COMMITTEES` | 724,780 | 53,656,664 | 5,004 | |
| `cast_names._CASTS` (`vote_id = any(...)`) | 71,359 | 76,610,683 | | |
| `cast_names._MEMBERS` (`distinct on (u.vote_id, p.id)`, 3 variants) | | about 102 million | | |
| `commit._STORED_CASTS` and `commit._RECOUNT_VOTES` | 1,357 | 47,271,130 | 9,296 | |
| `delete from core.bill_minhash where version_id = %s` | 1,556 | | 28,572 | 60,923,129 |

Causes:

1. The Congress runners read every person with a bioguide id (over 12,000 rows) on every run to
   look up the few dozen members one feed batch or roll call names.
2. The committer read the jurisdiction's committee list, with two `exists` subqueries for each
   committee, once for every bill it wrote, although the list changes a few times a session.
3. `link_cast_names` read every cast of every vote it was given, including votes whose casts were
   all linked already, and read the seated members once per vote, although they depend only on
   the vote's chamber and date. The people import's relink (`legislators.relink_chambers`) passes
   every vote with an unlinked cast since the import's earliest role on every run, so the same
   votes come back each time.
4. `drop_stored_repeats` read every cast of every vote with counts in the relink's batch, though
   only a vote with two identical unlinked casts can lose one; `recount_votes` read votes with no
   counts, which it never changes.
5. `core.bill_minhash` (973 MB) has its primary key on `bill_id` and no index on `version_id`, so
   the delete by version alone read the whole table on every call.

## Decision

All five are code changes. No migration, no new index.

1. `congress.live.PeopleByBioguide` replaces the map. Before each payload is parsed it reads the
   bioguide ids the payload names (`<bioguideId>`, `name-id="..."`) with
   `where bioguide_id = any(%s)`, once per id per run, and remembers an id with no person. A
   lookup the payload scan missed is read on its own. The map is made new for each run, so a
   member the people import adds is found by the next run, as before.
2. `committee_refs.committee_scope(conn, run_id)` is opened by `write_snapshot` for each bill.
   Inside it, `committees(cur, jurisdiction, session)` reads the list once per run and
   connection and gives every later bill of the run the same rows. It is read again:
   - after this process writes a committee, a committee seat, or a hearing of the jurisdiction.
     Every such write in `pipeline.commit` calls `committees_changed`. Until the writing
     transaction has ended (the next scope that starts on a connection with no open
     transaction), the jurisdiction's lists are read for one bill at a time and never kept for
     the run, so a committee from a rolled-back transaction is never served;
   - when a printed name fits no committee on the list: `resolve` reads the list once more for
     that name, so a committee another process stores during the run still resolves. A name
     that still fits none is not read again in the run;
   - by the next run. A run's lists go with their connection (a weak reference, so two
     databases never share one), and a connection keeps the lists of its last four runs.

   Outside a scope (`committee_links`, the Arizona and Texas testimony loaders, `commit_meeting`)
   the list is read as before. The prefetch of the list (decision 0364) is skipped when the run
   already holds it.
3. `cast_names._CASTS` reads only votes with at least one cast that has no person (through the
   `vote_casts_unlinked` index); a vote whose casts are all linked has nothing to link, split, or
   drop. `_MEMBERS` reads the seated members once per (chamber, date) and hands each vote that
   day's list in the same order (by person id) as before. Each cast row carries its vote's
   chamber and date, so this adds no statement: a changed bill keeps its round trips (decision
   0364, `tests/fast/test_k286_write_trips.py`).
4. `_STORED_CASTS` reads only the votes with two casts of no person and the same printed name,
   position, and member id; `unrepeated` drops nothing on any other vote, since two linked casts
   never share a person on one vote and only casts with no person are deleted. `_RECOUNT_VOTES`
   reads only votes with reported counts (`counts_match` is None without them), and the casts
   only of those votes.
5. `clear_version_text` deletes `where bill_id = (the version's bill) and version_id = %s`, an
   index scan on the primary key. A signature's version is always one of its own bill's versions:
   `text.related` takes the version from the bill's own versions, and `merge_carryover` moves the
   signature and the versions to the kept bill together. So the delete removes the same rows.

## Consequence

Each fix sends the same writes as before; tests in `tests/test_k707_normalizer_reads.py` count
the statements and rows (or read the plan with EXPLAIN) and check the results.

What a run can now see later than before:

- A committee seat or hearing another process writes during a run can change which of two
  same-named committees wins (`sat`). The run sees it at its next read of the list (a name that
  fits none, or its own write), or from the next run. Before, each bill read it fresh.
- A writer outside `pipeline.commit` that changes committees, seats, or hearings in the same
  transaction as a committer bill (none does today) must call `committee_refs.committees_changed`.

Not done here, and worth a follow-up: `legislators.relink_chambers` (outside this task's files)
still relinks every vote with an unlinked cast since the import's earliest role on every people
import, so casts that never link (a printed name no member fits) are matched again each time.
The rows each pass sends are now far fewer, but the calls remain. Remembering the roster a vote
was last matched against would end them.
