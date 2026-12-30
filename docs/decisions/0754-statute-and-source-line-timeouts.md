# 0754 Read statute parts, cross-references and a legislature's last read without a table pass

- Date: 2026-12-13
- Task: K-833
- Builds on: rules 23 and 25, decisions 0063, 0500, 0690, 0720, 0736

## Context

Production Postgres logs for 2026-12-12 12:00 to 2026-12-13 08:00 UTC showed the web role's 2 s
statement timeout cancelling three reads, steadily through the day rather than in bursts:

| Read | Timeouts | Code |
| --- | --- | --- |
| Cross-references between a part's children | 496 | `statuteReferenceEdges`, `apps/web/lib/data/statutes.ts` |
| A structural part's bills, `with recursive subtree` | 181 | `statuteBills`, same file |
| A legislature's newest live read | 110 | `latestRead`, `apps/web/lib/data/public.ts` |

Each cancelled read had already run 2 s, so together they were the database's main web load, and
they starved the on-device assistant's vote readers. Measured with read-only `EXPLAIN ANALYZE` on
production:

- **Edges.** The query joined every reference of the state to every child of the part with
  `LIKE`, twice: references x children x children. California's Government Code (21,699 children,
  31,574 references) and Penal Code ran past 15 s.
- **Part bills.** Every unstored part (under decision 0736's 5,000-link threshold) runs the walk's
  `filled` check, `not exists (select from core.statute_bill_links f where f.jurisdiction_id = $1
  and f.ancestors <> '{}')`. Postgres plans an `exists` as "stop at the first row" and chose a
  sequential scan of the 3 million links, reading 1,380,000 of them before California's first
  filled one: 2.0 s on its own. Every state's links are now filled, so the walk never runs, but the
  check still did. The ancestors arm also ANDed the GIN index with all 275,000 of California's
  entries in `statute_bill_links_cite` (400 ms cold).
- **Last read.** `order by finished_at desc limit 1` walked `runs_finished` backwards, filtering
  by legislature and feed. For a legislature none of whose feeds has a matching run (Rhode Island's
  bill feed is not in `LEGISLATURE_FEEDS`) it read all 273,000 runs: 550 ms warm, past 2 s under
  load.

The 12 s `with cur as (select distinct on (jurisdiction_id) id from core.sessions ...` statement in
the same logs is the normalizer's bill-text queue (`kestrel_normalizer` role, no statement
timeout), not a web read; it is left to the ingest side.

## Decision

- **Edges map each cite to its child by its own prefixes.** For the distinct cites the state's
  references name, the query lists each cite and its prefixes that end just before a full stop or
  a space, only at lengths a child's cite has, and keeps those that are a child's cite. The
  children's cites are gathered once as the keys of a `jsonb` object and looked up with `?`, not
  joined: the children's row estimate from `statute_nodes_children` is 1 for any parent, so a join
  nested the whole prefix set under each child (Minnesota ch. 609, 379 children: 29 s). The
  rollup is the old one, "the cite, or a prefix of it before `.` or ` `", with one difference: a
  child cite with a `LIKE` wildcard (`%`, `_`) no longer matches other characters in that place.
  On production the old and new queries gave identical edges for Cal. Code (586 edges), Minn.
  Stat. ch. 609, RCW 49.46 and 42 U.S.C. subch. I.
- **`filled` is a scalar subquery with its own order and limit.** `coalesce((select true ... where
  f.jurisdiction_id = $1 and f.ancestors <> '{}' order by f.jurisdiction_id, f.cite limit 1),
  false)` reads `statute_bill_links_cite` in order and stops at the state's first filled link
  (0.2 ms for California, 2 ms for Delaware). Postgres drops `order by` and `limit` inside
  `exists`, which is why the old form was a scan. The answer is unchanged; a state with no filled
  link reads only its own links. The walk stays, behind the same filter (decision 0720).
- **The ancestors arm compares `jurisdiction_id || ''`**, so the planner reads the GIN index and
  filters by state instead of ANDing a bitmap of every link of the state. A cite names one state's
  node, so the filter rarely removes a row.
- **`latestRead` takes one index entry per feed.** Migration `k833_live_read_idx` adds
  `runs_live_read on ingest.runs (adapter, jurisdiction_id, finished_at desc) where kind = 'live'
  and status in ('succeeded', 'partial') and finished_at is not null`. The query unnests the feeds,
  takes each feed's newest run through the index, and keeps the newest of those, with the feed
  name as tie-break. The index holds only finished live reads, a fraction of the runs, and its
  build waits for the table lock as decision 0063 says.

## Consequence

- Production timings (warm unless marked): the edges of Cal. Gov. Code 1.3 s cold (0.9 s of it
  the first read of its 21,699 child nodes, which the page's other reads have usually warmed),
  Minn. Stat. ch. 609 0.2 s; Cal. Fam. Code's count (an unstored part) 0.28 s, of which the
  `filled` probe is 2 ms where it was 0.3 s warm and 2.0 s cold; `latestRead` one index entry per
  feed instead of up to 273,000 runs.
- `apps/web/test/k833-statute-timeouts.test.ts` runs the frozen old SQL beside the new for edges
  and `latestRead`, and checks the plans: no pass over `statute_references` or `statute_nodes`
  for edges, an index scan of `statute_bill_links_cite` for `filled`, and `runs_live_read` for
  the last read.
- The edges still read every reference of the state for each request, 52,000 at most today
  (Minnesota). If references grow by an order of magnitude, the rollup should be stored with the
  references by the loader, as decision 0736 stored part bills.
