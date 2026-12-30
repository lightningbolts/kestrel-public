# 0916 The Housing topic is not House

- Date: 2026-12-24
- Task: K-1045. Builds on decisions 0066 (bill topics), 0904 (stored topic counts), and 0910
  (the housing/house stem-collision rule for bill searches).

## Context

Postgres stems "housing" and "house" to `hous`. The Housing topic's words include
`housing & (affordable | shortage | development | unit | authority | middle | social | public | supply)`,
so a bill that says "House" and "public" matches the Housing topic. In production about 1,700
of 17,500 Housing bills are there only for that reason. Changing the words is not the fix: phrases
lose 1,700 or more real housing bills. Decision 0910 already has the rule that keeps "House" out
of a housing search; this extends it to topic lists, stored topic counts, and the dashboard job.

## Decision

1. **Bill list.** In `billListWhere` (`apps/web/lib/data/public.ts`), test each chosen topic's own
   query with `collides`. When any topic's own query collides, add
   `stemCollisionCondition("b", <the same to_tsquery expression>)` beside `b.search @@ ...`. A bill
   that also matches another chosen topic stays, because the condition tests the same joined
   query. With no colliding topic, the SQL and parameters are byte for byte what they were.
2. **Dashboards job.** `services/ml/src/kestrel_ml/dashboards/stem_collision.py` copies the rule
   and is tested against `packages/schema/fixtures/stem_collision_cases.json`, as the web and
   ingest copies are. `count_topics` in `refresh.py` and all three
   `b.search @@ to_tsquery('english', t.q)` joins in `metrics.py` (the topics panel's current and
   prior sessions, and the topic leaders) receive a boolean beside each topic's words. The
   collision check sits in a `case` on that flag, so no other topic pays. The stem match stays a
   condition of its own: with it inside the `case`, Postgres could not use the search index, and
   four topics over one Congress session took 3.0 s instead of 0.6 s in production.
   `count_topics` keeps K-202's unpack-once
   `search || ''::tsvector` and its `offset 0` fences.
3. **Stored topic counts.** `ml.bill_topic_counts.query` is the key both sides compare. For a
   colliding topic it stores the words plus the fixed marker ` [housing is not house]`
   (`topicKey` in the web app, `topic_key` in the job); `to_tsquery` still gets the plain words.
   `count_topics`, `_bills_uncounted`, `topicCountedBills`, and `storedTopic` use that key, so an
   old row is ignored and the next hourly run recounts every legislature's Housing row. A shared
   `packages/schema/fixtures/topic_keys.json` holds the 22 expected keys; the web and job tests
   both compare their helper against it.

No migration, no new dependency, no new wording, and no UI change.

## Consequence

- A bill that only says "House" and "public" is no longer listed, counted, or shown on the
  dashboards under Housing. A tenant or public housing bill, and a bill with both words and a
  housing word, stays. Housing plus another topic still keeps a House bill matching that other
  topic.
- Existing stored Housing rows counted with the plain words are ignored until the next dashboards
  run, which recounts every legislature with bills and writes the marked key.
- Changing the words of any future colliding topic changes its stored key and invalidates old rows
  the same way.
- The shared cases and keys keep the web, ingest, and dashboards copies of the rule from drifting.
- Measured in production (read-only, 2026-12-24): counting Congress's 22 topics took 1.34 s with the
  rule and 1.36 s without it. The Housing list's first page took 0.66 s without stored counts. The live
  Housing total took 0.86 s warm (0.15 s before) and 3.4 s cold, so the topics should be recounted
  soon after the deploy; the stored count replaces it.
