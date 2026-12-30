# 0443 Move single carryover bills in bulk

- Date: 2026-12-01
- Task: K-373

## Context

Decision 0389 merges the two stored copies of each carried-over bill in Oklahoma, Hawaii, New
Hampshire and Virginia with `python -m kestrel_ingest.merge_carryover`. The merge also moves to
the term every bill of a term type that sits alone in one of the term's years. It ran one
transaction for every group, a single bill included. Each group took dozens of round trips. On
a dry run, the merge also made the terms again (`ensure_term` for every year) before every
group, because the last group's rollback had undone them.

The worker reaches the database over the internet, at about 60 ms a round trip. Measured in
production on 2026-12-02, the merge did about 720 groups an hour. The four states have about
40,000 groups (OK 11.5k, HI 14.2k, NH 3.6k, VA 10.6k), and almost all of them are a single
bill. A dry run would take about 55 hours, and the real run about as long.

## Decision

1. **Single bills in bulk.** For each term, the single bills move in two statements: one
   updates the bills' `session_id`, and one updates their votes' `session_id`. Both run in one
   transaction per term, which is rolled back on a dry run. They are counted as
   `bills_moved_to_term`, `votes_moved` and `groups`, as the per-group path counts them. The
   `pg_stat_xact_user_tables` check of `merge_group` wraps the two statements. A write to an app
   or ml row, or a foreign key error, stops the move, just as it stops a group.
2. **A stopped move is split.** When the bulk move is stopped, each half is tried on its own,
   down to a single bill. That bill goes to the per-group path, which tries it and reports it
   as left with its reason, exactly as before. One blocked bill costs about log2(N) more
   statements. The rest of the term still moves in bulk.
3. **Groups of two or more copies** keep the per-group path, `_keepers` order and `Blocked`
   check unchanged.
4. **Dry run.** A dry run makes the terms once and keeps that transaction open. Each piece of
   work (a group, or a bulk move) runs inside a savepoint and is rolled back to it. The
   transaction is rolled back at the end.

   `ensure_term` locks the year rows until its transaction ends: `on conflict do update ...
   where` locks the row even when the `where` is false (decision 0384). So a dry run would
   otherwise make a fast adapter's poll of that state wait until the dry run ended. To prevent
   that, the dry run rolls back and makes the terms again once `DRY_RUN_HOLD` (60 seconds) has
   passed. Each piece of work sees the same rows as in a real run, so the dry run's counts and
   left groups match the real run's.
5. **Order.** For each term, the single bills move first. Then each other group runs in its
   usual order. The left groups are listed in group order, as before. The single bills and the
   other groups never share a bill or a key, so the order changes no result.
6. **Progress** prints to stderr for each term: groups merged, left, and still to go. It prints
   after the bulk move, every 100 other groups, and at the end of the term. The counts still
   print to stdout, as before.

`merge_state(..., bulk=False)` keeps the K-316 path for every group. The K-373 test uses it as
the reference: it checks that the bulk path gives the same counts, left groups, reasons and
rows in all four states.

## Consequence

- The single bills of a term cost a fixed number of statements, whatever their number. The test
  checks that 40 more Oklahoma single bills add no statements. The run time now depends on the
  pairs, about 6,900 in production (decision 0389). At about 5 s each, as measured, a run takes
  about 10 hours instead of 55.
- A real run holds one transaction for each term's bulk move. It updates up to about 14,000
  bills and their votes, and it ends in seconds.
- Rules 2, 4, 5 and 26 hold. The bulk move writes no events and no deliveries. It changes no
  hash or `changed_at`, and it changes no app or ml row.
