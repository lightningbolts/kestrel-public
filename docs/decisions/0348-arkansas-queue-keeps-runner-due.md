# 0348 A queued Arkansas bill keeps the runner due out of session

- Date: 2026-11-29
- Task: K-266. Changes decision 0258 (the Arkansas bill runner) and builds on 0328 (worker jobs wait for their migrations).

## Context

A production freshness audit on 2026-11-29 found `ar-arkleg-bills` had no succeeded run. It has run twice. The 2026-11-28 backfill ended `partial` with 242 read timeouts. Run 5376, the first live run at 23:45 UTC, read 69 of those 242 bills, and every one failed on `column s.entity does not exist`. That query is `_OPEN_SPONSORS` in `pipeline/legislators.py`. It matches `schema.sql`: K-225 added `core.bill_sponsors.entity` in `k225_legislator_links`. The archbox ran the commit 11 minutes before the deploy applied that migration. Decision 0328 (K-252) now skips worker starts while the database is behind the code. Production has had the column since 23:51 UTC. No other module refers to the column wrongly: `pipeline/commit.py` uses it twice, also with alias `s` on `core.bill_sponsors`.

Nothing was lost. The cursor holds all 242 bills in `queue`, and the 69 failed ones also sit in `retry`. But Arkansas is out of session, so `fast.is_due` lets the runner start once a day, and a start reads about 70 bills before its 240 second budget ends. The queue would have taken four daily runs to drain.

## Decision

Out of session, the Arkansas bill runner is also due at every cron start (every 5 minutes) while its queue holds a bill that has no `retry` count. That is a bill the list or the backfill queued, or one the budget left. A queue that holds only bills waiting for a retry keeps the daily pace. Then a site outage cannot spend a bill's 12 attempts (`MAX_ATTEMPTS`) in an hour. A due run polls the Recent Activities list as usual, the same work an in-session start does.

## Consequence

- In production the next start after the merge reads the queue. The 242 bills reach core in about four 5-minute starts, and the retried ones go along while fresh bills remain.
- An out-of-session list change, or a large first load, drains at in-session speed. A quiet out-of-session day still costs one list read.
- Other fast adapters that queue work behind a time budget and use `fast.is_due` may drain slowly out of session in the same way. This change covers Arkansas only.
