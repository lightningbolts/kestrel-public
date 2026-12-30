# 0380 A past session's Open States scrape, written as a silent backfill

- Date: 2026-11-30
- Task: K-307. Builds on decisions 0004 (the K-03 backfill), 0014 (the live runner), 0043 (the
  silent baseline and re-keyed roll calls), 0057 (bill versions), 0312 (text job tiers) and 0376
  (Michigan Senate cast names).

## Context

Decision 0376 fixed the Michigan Senate scraper, which stored rows of several members' names as
one voter. On 2026-11-30 production still held 160 such roll calls, 158 of them in Michigan's
2023-2024 session. The current session corrects itself on the next scheduled scrape; a past
session never does, because scheduled runs scrape only the current session. Scraping 2023-2024
through the normal live path would write `vote.recorded` and other events for two-year-old
votes, which AGENTS.md rule 5 forbids. The owner chose (2026-11-30) to add a command that writes
a named past session of any state as a backfill.

## Decision

1. **One command, run by hand.** `infra/openstates/scheduled-run.sh <state> --session <id>
   [scraper ...]` checks the session (`live check-session`), waits for the state's lock, scrapes
   that session with the scraper image (`bills session=<id>` for each scraper; `os-update` takes
   a scraper's arguments after its name, so `entrypoint.sh` needed no change), and calls
   `python -m kestrel_ingest.openstates.live run --state <st> --scrape-dir DIR --session <id>
   --backfill`. `--session` and `--backfill` go together; either alone is refused. There is no
   cron line. The command is documented in `infra/openstates/README.md`.
2. **Only a session that has ended.** The Open States session's `end_date` must be before the
   run's day in the state's own time zone. A session with no end date, or one still going, is
   refused with exit 2 before the scrape: its changes are news, and only a live run may write
   them.
3. **The run.** `past_session_state` is a run of kind `backfill` (its counts carry
   `past_session: 1`). It stores the scrape output first (rule 3), then commits every bill of
   that Open States session, not only rows past the cursor, through the same `commit_snapshot`
   the live run uses, with `run_kind="backfill"`: no events, so no deliveries (rule 5);
   `changed_at` moves only when `content_hash` changes (rule 4). Loose votes go through
   `write_loose_votes`, which writes no events in any run. Casts are relinked as in a live run.
4. **Corrected roll calls through the committer, unchanged.** The committer already does what
   decision 0376 describes: a roll call whose new key is unknown takes over this source's stored
   roll call with the same chamber, date, motion, ayes and nays (it is re-keyed, and the upsert
   replaces its casts); one whose counts changed is a new vote, and the stored one, no longer
   published, gets `removed_at`. No second path into `core` was written.
5. **Versions.** A backfill records no `version.added` event. The committer queues a text job
   only for a version whose document is new, which is a version with no text, at the bill's
   backlog tier (decision 0312). A stored version with the same URL gets no job.
6. **The cursor does not leak: the backfill consumes its rows, and the live run never re-reads
   them.** Before it writes any bill, the run records in the state's `ingest.cursors` value,
   under `backfilled`, `{Open States session id: the newest updated_at of the session's bills
   and votes}`. `changed_since` skips a row of that session whose `updated_at` is at or before
   the mark, while the cursor still moves past it. The run never touches the cursor's
   `updated_at`, so a current-session change the scrape did not touch is still the live run's
   to announce. A mark the cursor has passed is dropped, and a mark at or before the cursor is
   never written. A past-session row changed again after the mark (only another past-session
   scrape could do that) is read by the next live run as usual.
7. **A failure in between holds the state.** From the scrape until the backfill has saved its
   mark, the file `.past-session-<state>` in the scrape folder makes the state's scheduled runs
   log "held" and stop, because a live run would read the rescraped rows as news. The backfill
   exits 0, or 4 when some bills failed to commit (the mark is saved; the errors are in the
   run's row), and either clears the file. Repeating the command scrapes again and clears it.
8. **Not the dump's history.** `is_baseline` (decision 0043) ignores a backfill run whose counts
   carry `past_session`, so a past-session run does not make a state's first live run silent.

### Why not the other choice

The task allowed instead having the live run write any bill or vote of a session that ended
before the run's day as history, with no events. That rule would drop real news: a governor
signs bills, and a chamber records final actions, after the session's end date, and a state's
end dates in the Open States metadata are sometimes the last legislative day, not the last day
anything happens. It would also make every live run depend on session dates being right. The
mark covers exactly the rows the backfill wrote, and nothing else.

## Consequences

- The production run for Michigan 2023-2024 is `infra/openstates/scheduled-run.sh mi --session
  2023-2024` on the worker server, after this is deployed. Afterwards, the check in decision 0376
  (casts with no person whose name is three or more words) should find no 2023-2024 rows.
- The run takes no slot of `scheduled-all.sh`, so while it scrapes, one more scraper than
  `OPENSTATES_MAX_PARALLEL` may run. It is run rarely, by hand.
- `test_k307_past_session_backfill.py` checks the run over Michigan fixture rows: no events or
  deliveries, the two corrected roll calls, versions, the leak case, idempotency, the session
  check and the shell script's flow.

## Amendment (K-310, 2026-11-30)

A past session whose history came only from the K-03 dump is not in `os` until the scrape imports
it, so `check-session` (step 1) found no session for Michigan 2023-2024 on production. Before the
scrape, the session check now reads the end date from `core.sessions` when `os` has no such
session. The rule is the same: the session must have ended before the state's own today. The write
step after the scrape still requires the session in `os`.
