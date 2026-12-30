# 0313 The text fleet renews its leases and writes texts in batches

- Date: 2026-11-28
- Task: K-235
- Builds on: decisions 0281 (the text fleet) and 0312 (the fleet on the schedule, leases that
  always expire).

## Context

1. **Fetched texts were lost to the lease.** The fleet claims up to its in-flight cap, fetches every
   site at once, and queues fetched texts for its writers. Writers publish about one text a second
   each, so with a deep queue a fetched text waited longer than the 30-minute lease. Since decision
   0312 every claim and the fleet itself end expired leases, so the job went back to pending, another
   worker fetched it again, and the first fleet's `complete_many` was fenced off by the attempt
   number. The fetch was wasted and the site was asked twice.
2. **Writers were the bottleneck.** `publish_text` takes about 15 round trips per text (one
   transaction to read, one to lock and write). From the worker that is about a second per text, so
   each writer connection moves about 3,000 to 3,600 texts an hour. Production is on Supabase Small,
   so more connections and more small transactions are the wrong answer: each commit is a WAL flush
   against the IO burst budget.

## Decision

1. **The fleet renews the leases it holds.** Every 10 minutes (at most a third of the lease) the
   claimer sets `locked_at = now()` for every job the fleet holds, whether claimed, being fetched,
   or waiting for a writer, in one statement (`jobs.renew_leases`). The update is guarded by
   `status = 'running'`, the attempt number, and `locked_by`, and touches only rows not renewed in
   the last 10 minutes, so a job is written at most once per renewal period. A fleet that dies stops
   renewing, its leases run out within 30 minutes, and `expire_leases` gives the jobs to another
   worker as before. The guard in `complete_many` and `fail_many` is unchanged.
2. **The fleet claims what it can write.** The in-flight cap is the rate the fleet settled jobs over
   the last 5 minutes times 10 minutes, clamped to between 300 and the configured maximum. Renewal
   keeps a long wait correct; the cap keeps it short, so a fetched text is published minutes after
   its fetch and the fleet does not hold thousands of jobs it cannot finish before it stops. Every
   settled job counts, failed ones too, so a run of failing sites does not throttle the fleet.
3. **Writers publish in batches.** A writer takes up to 25 fetched texts that are already waiting
   (it never waits to fill a batch) and calls `publish_texts`. It writes the same rows with the same
   rules as `publish_text`, which is now a batch of one:
   - Raw text objects go to the store first (rule 3), in parallel threads that open no database
     connection.
   - A batch works in rounds of at most one version per bill, so each version's neighbours and
     diffs are the ones the one-at-a-time path would see. Each round reads in one transaction, takes
     every bill's advisory lock in one statement (sorted, so two writers cannot deadlock), re-reads
     what it planned from, and writes text, line maps, sections, diffs, the old-pair cleanup and the
     follow-up jobs (`summarize`, `fetch_text_detail`, `refresh_related`, `fetch_enactment`) with
     one multi-row statement each, then commits once.
   - A version whose stored hash already matches is skipped (rule 4; idempotent). No step writes an
     event (rules 5 and 26 hold because none did before).
   - If any statement in a round fails, the round rolls back and its texts are published one at a
     time, so one bad text fails only its own job.
4. No migration, no new connection, no new setting.

## Consequence

- No fetch is lost while it waits for a writer, and a crashed fleet's jobs still return to the
  queue within one lease.
- A round takes about 17 round trips however many texts it holds. A batch needs one round per
  version of its busiest bill, so a batch of 25 texts from 25 bills is about 0.7 round trips a text,
  against about 18 before. On the Washington fixtures (120 texts on 37 bills, so several rounds per
  batch) with a simulated 30 ms round trip, one writer went from 1.05 to 4.22 texts a second and
  from 18.3 to 2.3 round trips a text. The fleet still opens one claimer and
  `KESTREL_TEXT_WRITERS` writer connections, and commits once per round instead of twice per text.
- Renewal adds one update per renewal period for the jobs held, not per job per minute. Because
  `locked_at` is indexed (`jobs_running_lease`) those updates are not HOT; at the 300 to a few
  thousand jobs a fleet holds this is a few thousand row versions every 10 minutes.
- Within a batch, follow-up jobs are inserted grouped by kind, so their ids are in a different order
  than one text at a time would give. Nothing reads job ids for order. A version deleted between its
  fetch and its write now fails with "no core.bill_versions row" instead of a `TypeError`.
- Diffs are still computed in the writer thread, so with fast round trips the writers may become
  CPU-bound; moving the diff into the parse pool is a separate change.
