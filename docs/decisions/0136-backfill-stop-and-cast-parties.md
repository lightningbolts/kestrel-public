# 0136: A stopped backfill closes its runs, and backfilled casts get their party

## Context

Two faults showed in the K-03 load.

- `k03.sh stop` sends SIGTERM. Python's default action for SIGTERM ends the process at once:
  no `finally` block runs, so each state's `ingest.runs` row stayed `running` with no
  `finished_at`, and only a later `--skip-done` pass or a hand edit could tell it apart from a
  live load. Catching `BaseException` alone does not help, because no exception is raised.
- `link_casts(cur, source, vote_ids)` filled `party_at_vote` and `district_at_vote` only on
  votes whose `source_key` starts with `<source>:`. Open States vote keys are
  `ocd-vote/...`, so every cast the backfill wrote kept a null party, although its person was
  linked and has a role.

## Decision

- The backfill installs a SIGTERM handler that only sets a stop flag. The loader checks the
  flag before each bill, before each commit, before loose votes, and between sessions, and
  raises `Stopped`, a `BaseException`, so the per-bill retries pass it through. The open batch
  is rolled back, the run is closed as `failed` with the reason `Stopped: ...`, and the load
  exits 1 without its retry pass. Each `--jobs` worker process installs the same handler,
  since `k03.sh stop` signals the whole process group. A state not yet started is skipped.
- `link_casts` with vote ids fills party and district by vote id (`fill_cast_roles`), for
  any source. Without vote ids it still selects votes by the source's key prefix, which the
  sources that call it that way (the Washington roster) use.

## Consequence

A stopped load leaves no run `running`, and no bill half written: a stop takes effect within
one bill's writes per writer. Casts the backfill writes from now on carry the party and
district from the member's role. Casts already stored with a null party are filled when their
bill is rewritten; the relink after K-03 rewrites only the states it picks, so others keep
nulls until a later pass fills them.
