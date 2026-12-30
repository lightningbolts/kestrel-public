# 0713 The assistant's structured query tool and per-turn result handles

Date: 2026-12-10

Task: K-742. Builds on decisions 0063, 0157, 0687, and 0703; K-735 adds the chat loop that calls this code.

## Context

The assistant chat planned for K-735 runs a tool loop in the Cloudflare Worker over the existing MCP tools. Frontier assistants do two things well that a page-shaped tool list does not: they keep large results out of the model's context and refer to them by name, and they write a structured query instead of paging through rows. Kestrel's bill pages already have the data and the indexes; what was missing was a safe way for the model to ask for a slice of it without writing SQL.

The spec and AGENTS.md rule 25 make the database the limit: no page or tool may run a heavy query when a user asks. The 2026-12-09 incident (decision 0687) showed that an unbounded read costs the product real money, so the query path needs a plan check, a statement timeout, and a daily budget, not just a row cap. Rule 11 keeps testimony individuals out, and rules 15 to 17 keep `app` data and workspaces out of a public tool.

## Decision

### 1. Result handles

`apps/web/lib/assistant/handles.ts` holds one in-memory `HandleStore` per turn.

- `keep(toolName, rows, meta)` stores up to 5,000 rows under `r1`, `r2`, ... A turn holds at most 20 handles, 20,000 kept rows, and 8 MB of kept rows; a call that would pass any cap is refused with a clear error and stores nothing. A handle keeps the first 5,000 rows of a larger result and records `row_count`, `kept`, and `truncated`.
- `present(result)` returns the JSON unchanged when it is at most 4,096 bytes. A bigger result with a row array (the first top-level array of objects, whatever its name: `bills`, `rows`, `filings`, ...) is kept and replaced by `{...rest, handle, row_count, kept, columns, preview}`, where `rest` is every other field (`definition`, `capped`, `as_of`, ...) and the preview holds the first five rows with every string cut to 200 characters. The other fields also stay on the handle's `meta`, so a query's definition and cap survive the handle. A bigger result with no row array is returned unchanged, because there is nothing to keep.
- `rows(id)`, `has(id)`, and `list()` read the store. `list()` returns no rows. Nothing is persisted: the store ends with the turn.
- `query` never reads a handle. Handles are inputs to the next build's sandbox and to an answer's sources.

### 2. The query shape

The model sends JSON, never SQL. Strict validation refuses unknown keys:

```
{ "from": "<view>", "join": ["<view>", ...], 
  "where": [{"field": "<view.col>", "op": "eq|ne|in|gte|lte|between|contains|is_null|not_null", "value": ...}],
  "group_by": ["<view.col>", ...],
  "aggregates": [{"fn": "count|count_distinct|sum|min|max", "field": "<view.col>", "as": "name"}],
  "order_by": [{"field": "<view.col or aggregate alias>", "dir": "asc|desc"}],
  "limit": 1..10000 }
```

The defaults are `join: []`, `where: []`, `group_by: []`, `aggregates: []`, `order_by: []`, and `limit: 100`. At most three joins, 50 filters, four `group_by` fields, ten aggregates, and ten `order_by` entries are allowed. A plain query returns every exposed column of the `from` view and every joined view, named `view.column`. A grouped query returns the group fields and the aggregates. The order is stable: ties fall back to the group fields, or to the `from` view's id.

### 3. The registry

`apps/web/lib/assistant/query/registry.ts` is a TypeScript registry, not database views. Each view names its exposed columns and types, its own FROM and WHERE (with soft deletes and the `/bills` appointment rule built in), and its fixed join edges. The allowlist is `bills`, `sponsors`, `referrals`, `hearings`, `actions`, `roll_calls`, `positions`, `committees`, `committee_members`, `cutoffs`, and `lobbying`. A join not in the registry is refused, so a model cannot walk from a bill to an `app` table.

- `referrals` is `core.bill_actions` with `'referral-committee' = any(classification)` and a committee. Its `heard_before_cutoff` column is true when a hearing on that bill in that committee started on or before the session's policy committee cutoff; it is null while the cutoff is still in the future or when no cutoff is stored, because a cutoff that has not arrived has decided nothing. A referral with no chamber gets no cutoff rather than the opposite chamber's. That derived column is what makes the committee-chairs question a query instead of free-form SQL.
- `sponsors`, `actions`, `roll_calls`, and `positions` apply the public pages' filters: a removed bill is absent, and a bill whose classification includes `appointment` is absent (the vote lists already exclude appointments). `committee_members` joins `referrals` and `hearings` on the committee **and** the session, so a chair from another biennium is never attributed to this session's referrals.
- `positions` exposes `position` exactly as stored: `aye`, `nay`, `present`, `not_voting`, `excused`, `absent`, `paired_aye`, `paired_nay`, and the committee report signatures `do_pass`, `do_not_pass`, `without_recommendation`, and `refer`. The registry, the tool description, and `QUERY_DEFINITIONS.positions` all say so; nothing maps a signature to an aye or a nay (rule 9).
- `lobbying` is the PDC and LD-2 read K-734's `find_lobbying` uses: `core.lobby_reports`, its jurisdiction, and a lateral to the newest `core.lda_filings` behind the report. No testimony table is read.
- **Never exposed:** every `app` table; `ingest.raw_objects` or any raw payload; emails; API keys; and any testimony individual. Testimony organization names and counts are not in a view either, because the query tool does not need them.

### 4. One parameterized statement

`compile.ts` builds one SELECT. Every value becomes a `$n` parameter; the comparison values carry an explicit cast, while the three `contains` filters bind the pattern without a cast (`strpos(lower(...), lower($n))`, `text[] @> array[$n]`, and `jsonb @> $n::jsonb`). Every identifier comes from the registry. A field is `view.column` and must resolve there, an aggregate alias must match `^[a-z][a-z0-9_]{0,39}$`, and a join's ON clause is a fixed registry string. A value is never concatenated into the text, so `"x'; drop table core.bills; --"` is a parameter, not a statement.

Registry lookups use `Object.hasOwn`, so names inherited from `Object.prototype` (`constructor`, `toString`, `__proto__`) are refused like any other unknown view or field.

The statement asks for `limit + 1` rows, so the result can say `capped` without a count query.

### 5. Guards, in order

1. **Validation.** Shape, views, joins, fields, operations against types, row caps, and the limits above. A validation failure reads no database and counts nothing.
2. **Daily budget.** Workers KV, key `assistant:query:<UTC day>:<user id>`, the same day function as `lib/mcp/usage.ts`. 50 queries a day on the free plan and 200 on every paid plan, per user. A refused query over the cost ceiling still counts; a validation failure does not.
3. **Plan check.** Inside a read-only transaction, `set local plan_cache_mode = force_generic_plan` and run `explain (generic_plan, format json) <the same statement>` with no parameters. Postgres 16 and later supports `GENERIC_PLAN`, and production runs 17. A `Total Cost` over `QUERY_COST_CEILING` is refused before the statement runs. No prepared statement is created, so nothing stays on a pooled Hyperdrive connection for another client to hit (decision 0340); the earlier `PREPARE`/`EXPLAIN EXECUTE`/`DEALLOCATE` path is gone.
4. **Run.** `set local statement_timeout = '2s'` in the same transaction, then run the one parameterized statement and keep at most `limit` rows. SQLSTATE `57014` becomes "That query took too long. Narrow the filters or add a date range." The read path is the MCP tools' own: the shared public cache on a free plan, otherwise a read-only transaction as the user. It is never a write. A stale-while-revalidate refresh inside `sharedRead` runs in the background and is not counted against the daily budget; the budget counts the user's questions, not the cache's own revalidation.

`QUERY_COST_CEILING` is `150_000`, set from the supervisor's production measurements on 2026-12-10 (read-only, `EXPLAIN (GENERIC_PLAN)` on production Small compute):

| Question | Generic-plan cost | Outcome |
| --- | ---: | --- |
| bills by stage, one state | 9,585 | allowed (bitmap scan `bills_last_action` by jurisdiction) |
| one legislator's positions (`positions.person_id = $1`) | 5,449 to the limit, 11,136 total | allowed (`vote_casts_person_lookup`) |
| whole-state vote positions joined to `roll_calls` | 570,489 | refused: Parallel Seq Scan of 13.4M `vote_casts` |

A realistic one-state or one-person question costs 5,000 to 110,000. The generic plan prices every state at the average size, so a large state can still cost more than its estimate; the 2 s statement timeout is the real backstop for those. The production committee-chairs measurement also proved why the session is required: without a session match the nested loop removed 30,744,097 rows (9,268 ms on WA) and returned 0 rows. `blockedInCommittee` now requires `sessionId`, and the registry's `committee_members` joins carry the session.

When a query reads `referrals.heard_before_cutoff`, `referrals.committee_cutoff_on`, the `cutoffs` view, or filters `committee_members.role`, `runQuery` adds `notes: string[]` to the result. One small indexed read of `core.session_cutoffs` and `core.committee_members`, scoped to the states the query names (or returns), says which queried legislature has no stored cutoffs or no recorded chair or vice chair. On production today only Washington has cutoffs and Washington has no chairs, so the chairs question returns a note, never an unexplained empty list. Every note string carries a `// COPY: Neon` marker.

### 6. Result, definitions, and as-of

The result is `{columns, rows, row_count, capped, as_of, definition?}`.

- `as_of` is the newest `timestamptz` value among the selected columns, or null when the query selected no time column (dates are legislative dates, not fetch times). It is never the current clock.
- `definition` is present when the caller supplies one from `QUERY_DEFINITIONS` or the query's own fields require one: `referrals.heard_before_cutoff` adds `blocked_in_committee`, `positions.position` adds `positions`, and `committee_members.role` adds `committee_chair`. Several definitions are joined in one string, the caller's first. The answer must state it first. `blockedInCommittee({state?, sessionId, limit?})` returns the query and `QUERY_DEFINITIONS.blocked_in_committee`: "Blocked in committee means the bill was referred to the committee and given no hearing before the session's committee cutoff." It groups blocked referrals by committee and chair, most bills first, and requires the session id.

### 7. No new index

Every view reads an existing path: `bills` by jurisdiction and stage, sponsors by bill, actions by bill and date, votes by bill, casts by vote, hearings by committee, committee members by committee, and cutoffs by session. The `lobbying` lateral uses `lda_filings(report_id)`, which K-734's `k734_lda_filings_idx` adds. K-742 therefore adds no migration and no index; the seeded plans are in `docs/tasks/K-742.md`, and production re-checks them.

### 8. The `run_code` sandbox

The same task adds `apps/web/lib/assistant/sandbox/`: the model's function runs in QuickJS compiled to WebAssembly, inside a Web Worker, on the reader's machine. This is not a web request and does not touch the Workers CPU limit (AGENTS.md rule 24).

- **Packages.** `quickjs-emscripten-core` 0.32.0 and `@jitl/quickjs-wasmfile-release-sync` 0.32.0, with `@jitl/quickjs-ffi-types` as their one transitive dependency. The owner approved the MIT license on 2026-12-10. No other dependency is added.
- **Isolation.** Each call gets a fresh QuickJS runtime and context, so nothing (including a prototype change) carries between calls. The only globals are a deep-frozen `handles` and a captured `console.log`; there is no `fetch`, timer, `require`, module loader, or `import()`.
- **Limits.** 2 s wall clock, 64 MB heap, a 1 MB stack, a 256 KB result, 50 log lines, each line cut to 2,000 characters, all logs at most 16 KB, and inputs at most 16 MB (checked before they are parsed a second time in the heap). The worker loads the module at startup, posts `started` before each call so the outer clock waits for the module and for the request ahead of it, and the client runs one request at a time. An outer 1.5 s grace terminates a worker that never answers.
- **Loading.** The sandbox is loaded only from the future assistant drawer; no route or component imports it. The client test walks the import graph from `app/` and `components/` through `lib/`, and `make check` runs `apps/web/scripts/check-first-load-js.mjs`, which fails when a route's first-load chunks contain QuickJS.

## Consequence

- The model can ask one precise question over eleven views without writing SQL, paging, or copying rows it does not need. Every value is bound, every identifier is from the registry, and `app` is unreachable.
- A query that passes validation is counted before it is planned, so a model cannot spend the day probing the cost ceiling for free. The 2 s timeout and the cost ceiling protect the database even when the budget is not spent.
- The generic-plan estimate and the one-shot parameterized run are not guaranteed to be the same plan. The estimate is conservative (decision 0687's generic plan), and the 2 s statement timeout is the real backstop, especially for a state larger than the average the generic plan prices. No prepared statement is created, so a pooled connection carries no state between clients.
- An empty result is explained: when a query depends on cutoffs or on chairs, `notes` names the state that has none instead of leaving the model to guess. The note query is one small indexed read of two small tables.
- The handles are per turn and are not a cache. A later tool that needs the rows passes the handle id to the sandbox, which reads the store, not a new database read. The sandbox is the only consumer of a handle, runs on the reader's machine, and never enters a route's first load.
- The view names, column names, operations, and definitions become a model-facing contract. A field is added, not renamed or removed, and a new derived measure gets its own definition and fixture.
- No migration, no route, no page, and no MCP tool is added here. K-735 registers `QUERY_TOOL` and calls `runQuery`; the existing tools and their pinned `tools/list` entries are unchanged.
