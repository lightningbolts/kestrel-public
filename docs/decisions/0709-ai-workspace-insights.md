# 0709 Ask AI on workspace insights

Date: 2026-12-10

Task: K-729. Builds on decisions 0682, 0687, 0702, 0704, and 0706.

## Context

K-725 made a workspace subject (`ws_insights`) and its route boundary: a session, a membership
read through `inWorkspace`, a Team or Firm plan, and answers with `workspace` visibility, read with
`private, no-store`. K-726 built the public kinds' facts but left `ws_insights` without a builder, so
generating a workspace brief answered 404. The dashboard page already renders the precomputed rows
in `app.ws_pipeline`, `app.ws_panels`, `app.ws_pipeline_daily`, and `app.ws_district_figures` through
`insights()`, `pipelineTrends()`, and `districtMembers()`.

The spec does not say how a workspace brief is written, where its panel sits, or how its counts link
back. Rules 15, 16, 18, and 25 and decision 0687 still bind: workspace reads go through `lib/db`,
generating needs the shared daily limit, and a page render must not run a builder or add a read.

## Decision

1. **One builder for the whole dashboard.** `lib/ai/subjects/facts/ws_insights.ts` registers the
   `ws_insights` builder. It receives the workspace transaction the route already opened through
   `inWorkspace(..., readOnly)`, so row-level security limits a guest to their client and the helper
   fixed the workspace. The builder calls the page's own reads, `insights(tx)`,
   `pipelineTrends(tx, null, null)` only for the whole dashboard, and
   `districtMembers(tx, null, layer, abbr)` only for the districts part, for the map the page opens
   first, and writes a capped facts block from them. It runs on every generate request (hit or miss)
   and the on-device input route; a page render imports none of it.
2. **Whole and one-part facts.** An id without a part gives what a weekly brief and "what moved"
   read: tracked and moved counts, this week's hearings and cutoffs, needs-attention counts, the
   position scoreboard, daily trend changes, movers, and states. An id with a part gives that one
   panel's rows only. Fiscal is named as living on its own page: its amounts are OFM figures with a
   notes page, not bills behind a dashboard count, so it is not given a bill-list link it does not
   have.
3. **Every count links to its bills.** Dashboard counts link to
   `/w/<ws>/insights/bills?panel=...`, built by `figureHref` with the guest's client when there is
   one. A bill's own figure (a mover's seven-day change, a stale bill's days, a roll call's Aye and
   Nay counts) links to that bill or roll call, as the page's own number does.
4. **Client scope in the key.** A guest's facts hold only their client's rows because the
   transaction does, and the route's cache key already carries `clientId` (decision 0702), so a
   guest's brief is a separate answer from the workspace-wide one and from another client's.
5. **Mount and part.** The panel mounts on `/w/[ws]/insights` only in the page's paid branch, so
   other plans keep their existing plan note and get no panel. The subject is the page's workspace
   and its existing `updatedAt`; the panel reads nothing for AI. A part-required task ("Explain one
   panel") opens on the mount's `part`, which the page sets to the dashboard's leading pipeline
   panel; whole-subject tasks strip the part from the id. This is the first use of an optional
   `SubjectMount.part`, so a later page can pass another panel without changing the registry.
   Because the facts cover the whole workspace, the page's client and legislature filters do not
   narrow the brief: when either is set, the mount shows one line saying the brief covers the whole
   workspace. A future mount whose id already carries a part (K-728's dashboard or district map)
   loses that part for a whole-subject task, because `subjectForPreset` returns the base id; a test
   now pins today's part-free mounts, and K-728 must change that helper before mounting one.
6. **No migration.** The builder reads existing tables through their existing indexes. The route,
   storage, RLS policies, and cache key are K-725's and do not change.

## Consequence

- A member sees the workspace brief; a non-member gets 404 and no hint the workspace exists; a
  client guest sees only their own client's brief. An Advocate workspace gets 403 `plan_required`
  from generate before a facts read.
- A panel answer is a separate answer from the whole-dashboard brief, because its facts differ and
  the cache key hashes the facts.
- The dashboard page's first load carries only the mount stub; the facts builder runs on every
  generate request, hit or miss, and its reads stay on the generate path, never on page render.
