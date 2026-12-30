# 0363 Rhode Island reads and writes only what changed

- Date: 2026-11-29
- Task: K-285. Follows decisions 0095 (a state's roll call feed takes over Open States' copy), 0149 (change feeds and conditional GETs), 0187 (the Rhode Island adapter), 0310 (runs give their slot back), and 0341 to 0344 (the incremental pattern).

## Context

The brief gave production numbers for `ri-rilegislature` on 2026-11-29: about 7 runs a day, each about 1,598 seconds, with 640 requests, 768 changes and `stopped_for_time`. The worker's run log shows that these are the averages of the first load's two runs, not live polls. Run 5736 made 900 requests (`budget_spent`, `stopped_for_time`) and wrote 814 roll calls and 358 versions (1,172 changed). Run 6234 made 380 requests and wrote 364 roll calls, and that closed the backfill. (900 + 380) / 2 = 640 and (1,172 + 364) / 2 = 768. Since then every start has been "not due (out of session)". `fast.run_cycle` sets a time limit only on a backfill. Every roll call and version in a backfill is new, so all of them count as changed. In production, 19 documents wait for bills core lacks.

Measured on the recorded fixtures (6 bills seeded, so 3,376 text documents wait for bills core lacks):

- Parsing is deterministic. A page parsed twice gives the same roll call. A second run over the same payloads writes, stores and records nothing (rule 4). No false change was found.
- Requests were few. A quiet in-session poll sent 5: two day lists, two text indexes (304), and today's day page.
- Our own database work took the time. On every run, even after a 304, each waiting document went back through `commit_feed_versions`, one locked lookup per bill. On the fixtures that was about 3,000 statements per quiet poll, and 3,079 for a poll during a sitting, against a few requests. Production has 19 waiting documents, so a quiet poll there cost less. The larger production cost was a changed text index, which happens several times a day in session: every listed document went back to the database (3,364 in run 5736), about two statements per bill for about 2,500 bills. Each statement is a round trip to the pooler.
- A day page holding a roll call that waited for its bill was fetched again on every run, for up to 288 runs.
- A backfill saved its cursor only at the end. Its 900-second limit could not stop it before its 900-request budget ran out, which is why run 5736 ran about 1,600 seconds.

## Decision

- **One query of the session's bills a run.** It runs only when something waits. It replaces the per-bill locked lookup that decided whether a waiting document or roll call could go on. A reference with no bill, or two, still counts as no bill (`find_bill`'s rule). Only documents and roll calls whose bill core holds go to the database.
- **A changed text index sends only what it adds.** The last index is read from the raw store by its SHA-256 and compared with the new one. Only new documents, and waiting documents whose bill core now holds, go to `commit_feed_versions`. When the old index is not in the store, every document goes, as before. A document no longer listed stops waiting, as before. One the backfill listed stays history when its bill arrives (rule 5).
- **A waiting roll call costs no request.** Its cursor entry says why it waits (`bill` or `fetch`), its tries, since when, and its bill. Once its bill is in core, its day page is read from the raw store, not the site, and only its report is fetched. A roll call whose bill core lacks after 7 days (`MAX_WAIT`, the week other feeds use) is reported and given up. This was 288 runs before.
- **Failed reports are capped.** At most `RETRY_PER_RUN` (10) are fetched again a run, fewest tries first. Each is reported and given up after `MAX_ATTEMPTS` (48, four hours of 5-minute runs).
- **A small sweep.** Each live run reads settled days again, least recently read first: `SWEEP_MIN` (2), or the share of the days that the time since the last run is of a day. In session that is 2 days every 5 minutes, so every day of a 90-day session is read several times a day. Out of session, on the one daily run, it is every day. An unchanged page costs its one GET and stores nothing. A changed one is stored and its new roll calls are written. A roll call taken before the backfill started stays history (rule 5).
- **A backfill saves its cursor after each day.** The 900-second limit then stops it at that point, and the next start resumes with nothing read twice.
- A day is no longer marked `open` because it holds waiting roll calls. `open` now means a run was cut short in that day. The day's SHA-256 is always saved. A cursor from before this change has days that are `open` with a bare retry count: each is read once more and rewritten in the new form.

## Consequence

- A quiet in-session poll on the fixtures sends 7 requests (two lists, two 304s, the sweep's two days) and 9 database statements, down from 5 requests and about 3,000 statements. At one request a second that is under 10 seconds.
- A poll during a sitting with three new roll calls and one new version sends 10 requests and 57 statements (3,079 before), and writes exactly its 4 events.
- The out-of-session daily run reads every listed day once, about 90 requests for a full session. Those pages are unchanged and store nothing.
- This adapter reads roll calls and versions only. Actions and sponsors come from Open States, because `status.rilegislature.gov` is disallowed by its robots.txt. Their freshness is outside this adapter.
- A first load still costs one request and one `commit_bill_votes` per roll call, about 2,700 for a full session. Making each write cheaper is K-286's shared work (decision 0364).
