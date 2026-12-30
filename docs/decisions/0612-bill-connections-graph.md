# 0612 Bill connections graph on the public bill page

- Date: 2026-12-06
- Task: K-576. Builds on K-54 (`core.related_bills`), K-562 and decision 0603 (`StatuteWeb` and the
  workspace overlay pattern), decision 0447 (design tokens), and AGENTS.md rules 15, 16, 17, and 25.

## Context

Production already precomputes bill-to-bill links in `core.bill_relations` (companions, replacements,
and prior-session bills) and `core.related_bills` (MinHash text matches within and across states).
The bill page previously surfaced only text matches in a sidebar box and gave no way to explore
how a bill connects to its companions, earlier sessions, and multi-hop neighbors.

## Decision

1. **Bidirectional precomputed reads.** `apps/web/lib/data/billGraph.ts` reads both
   `core.bill_relations` and `core.related_bills` in both directions (`bill_id = $1` and
   `related_bill_id = $1`), skipping removed bills (`removed_at`) and rows with a null
   `related_bill_id`. Similar edges are filtered to `similarity >= 0.5` and capped to the top 5 by
   rank per bill so each ring stays readable. No aggregation runs over whole tables per request.
2. **In-place expansion endpoint.** `GET /api/bills/[id]/graph` is a public route (`route.public`,
   covered by the middleware's per-IP rate limit and listed in `PUBLIC_ROUTES`) that returns one
   ring of `BillGraphData` JSON for a bill UUID, cached for 60 seconds.
3. **Connections panel and Graph / List switch.** The public bill page adds a "Connections" section
   with a one-row segmented control (`<Segmented />` with `<SegThumb />`) keeping `?links=graph|list`
   in the address. When a bill has no links, the panel is omitted completely.
4. **Radial graph layout and accessibility.** Following `StatuteWeb`, the graph lays out in the
   browser with the current bill in the centre (marked by size and outer ring, never red or blue)
   and connected bills ringed by hop distance. Each edge kind has its own line style (solid for
   companion, dashed for earlier session, long-short dash for replaces, dotted for similar in this
   state, sparse dots for similar in other states) with a matching legend. Labels radiate outside
   the circle, truncated to 24 characters with a `<title>` carrying the full bill identifier and
   title. Every node is reachable by Tab; clicking or pressing Enter expands its links in place and
   selects it to show a direct link to open the bill page. Nodes are capped at 150 with an explicit
   note. Under `prefers-reduced-motion: reduce`, positions settle immediately. Before hydration (and
   with scripts off), the grouped List renders as the fallback.
5. **Workspace position overlay.** When signed in, a "My positions" toggle (`?mine=1`) reads the
   workspace's own positions through `inWorkspace` in `apps/web/lib/db` (never cached, client
   positions excluded) and colours nodes by position: navy support, amber oppose, pale blue no
   position, neutral untracked.

## Consequences

- Expanding a node in the browser triggers one lightweight public JSON request per node; repeated
  clicks on an already-expanded node do not re-fetch.
- `core.bill_relations` currently indexes `(bill_id, related_bill_id, kind)` but has no separate
  index on `(related_bill_id)`. Adding `create index bill_relations_related on core.bill_relations (related_bill_id) where related_bill_id is not null` in a follow-up schema migration will keep reverse lookups fast as `prior_session` rows grow.
- No new dependencies or stylesheet files were added; styles live in `apps/web/app/styles/bills.css`
  using existing theme tokens.
