# 0787. Universal Connections Web and Tree Explorer

## Context

Bill and statute pages previously showed isolated single-entity graphs without surfacing policy direction comparisons, cross-entity links across people and committees, or a way to trace how any two legislative records connect.

## Decision

Add a shared public `/connections` page and `/api/connections` endpoint backed strictly by indexed `core` reads (`core.related_bills`, `core.policy_directions`, `core.bill_sponsors`, `core.committee_members`, `core.statute_bill_links`, `core.statute_references`) under a 3-second local statement timeout with per-group savepoint fallbacks. Signed-in readers receive optional read-only workspace bill position overlays (`support`, `oppose`, `neutral`) through `inWorkspace(..., { readOnly: true })`. Provide a Canvas Web view, radial Tree view, ruled Table view, edge-type filters, click-to-recenter trail, and a bounded 2-hop two-entity shortest-path finder, linked from Bill, Person, Committee, and Statute pages as well as the site footer.

## Consequence

Readers can explore relationships across bills, statutes, legislators, and committees with concrete metrics (similarity %, policy direction agreement/opposition, co-sponsorship overlap, statutory action) and trace connections between any two records without adding new database tables or risking unindexed queries.
