# 0615 Linear U.S. Code link extraction and per-batch commits in `statutes links`

- Date: 2026-12-06
- Task: K-586 (finding from the post-merge check of the 2026-12-05 performance audit, PERF-09 area).

## Context

On 2026-12-06 the production `statutes links` pass ran for over eight hours at full CPU. It held
one transaction, with locks on `core.bills`, the whole time. The K-581 deploy's
`drop index core.bills_origin_chamber` timed out waiting for that lock, so web and worker deploys
were skipped until the owner approved ending the connection.

Two causes:

1. `us_links._subjects` scanned every cite in a section for every amending verb and sliced the
   text from each cite to the verb, even though a subject must end within 300 characters of the
   verb. `_cites` checked overlaps with a linear scan. The work grew roughly with
   verbs × cites × length, so doubling a section cost 6 to 8 times as much: 0.8 s for 125 KB,
   6.3 s for 250 KB, and hours for a multi-megabyte omnibus section.
2. `store._refresh_us_links` streamed every live U.S. bill section in keyset batches but
   committed only at the end, so the transaction lasted the whole pass.

## Decision

- `_cites` returns cites sorted by end. `_subjects` uses binary search to read only the cites
  that end within the 300-character window before the verb. `_overlaps` uses binary search on the
  sorted, disjoint spans. The add-cue check searches each scope once. The output is unchanged: the
  old and new extractors agree on all 4,030 bodies tried, the K-574 test bodies plus 4,000 random
  amending texts. A 4 MB section now takes about 1 s.
- `refresh_links(..., commit_batches=True)` commits after the orphan delete and after each batch.
  Only the `links` command sets it. Other callers, such as the RCW load, keep owning their
  transaction. Each batch makes its own sections match their bodies, so a run cut short leaves
  every finished batch correct, and the next full pass redoes the rest.

## Consequence

A `links` pass holds locks for one batch at a time, so production migrations no longer wait on
it. Readers can briefly see a partly refreshed set of U.S. links during a pass, which is
acceptable because links are derived data. PERF-09's incremental cursor is still open; this
change makes the full pass fast enough that the cursor is an optimization, not a blocker.
