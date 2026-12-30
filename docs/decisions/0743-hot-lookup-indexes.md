# 0743 Index three hot lookups

## Context

On 2026-12-12, production recorded 353,497 calls to `statuteActivityAsOf()` in 56 hours,
averaging 3.9 ms and totaling 154 million buffer hits. The primary key puts `cite` between
jurisdiction and session. For California, finding one timestamp read 13,368 rows across
1,177 pages.

Two more lookups had no index (production, 2026-12-12). `LOAD_COMMITTEES`
(`pipeline/committee_refs.py`) ran 175,874 times in 56 hours, 182 million buffer hits: it reads a
jurisdiction's top-level committees, but `core.committees` has no index on `jurisdiction_id`, so
every call scans all 3,882 committees (1.6 million seq scans since the stats reset). Its "sat in
the session" test, `exists (... core.hearings h where h.committee_id = c.id and h.session_id = $1)`,
is planned as a seq scan of `core.hearings`: the only committee index there is partial
(`removed_at is null`) and lacks the session, and the query counts removed hearings on purpose.

## Decision

Add `statute_activity_asof` on `core.statute_activity (jurisdiction_id, session_id, computed_at desc)`.
With both leading keys fixed, PostgreSQL can read the newest timestamp at the index endpoint.
Keep the existing `max(computed_at)` query and its null result for an empty session. No cache is needed.

Also add `committees_jurisdiction` on `core.committees (jurisdiction_id)` and
`hearings_committee_session` on `core.hearings (committee_id, session_id)` (not partial, so
removed hearings still count, as the query intends). No query changes.

## Consequence

The daily rebuild and committee and hearing writes each maintain one more index; all three tables are small (387k, 3.9k and 49k rows). As in K-753, the migration uses a regular
index build, which can block writes while it runs.

Schema test 29 checks that `EXPLAIN` on 1,000 sample rows shows a Limit over an Index Only Scan
using `statute_activity_asof`. Run that check in the database test suite. After deployment,
confirm the plan for California in production and compare buffer hits per call.
