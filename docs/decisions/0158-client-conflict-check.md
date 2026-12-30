# 0158 Client conflict check

Date: 2026-11-26

Task: K-62.

## Context

Spec section 18 (B1) asks for a flag on a bill, a companion, or a close match where two of a firm's clients hold opposite positions, or where one client's position differs across linked bills, shown on the item, the client page, and a list, with an admin acknowledgment written to `app.audit_log`. Decision 0141 fixed the rule (any support grade against any oppose grade; neutral, concerns, and monitor never conflict), and K-88 wrote it as `isConflict` in `packages/schema/src/positions.ts`. The spec does not say where a flag is kept, what an acknowledgment covers, what "close match" reads, or who sees a flag.

## Decision

1. **Computed when read, never stored.** `apps/web/lib/data/conflicts.ts` pairs the workspace's client positions (`app.positions` with a client that is not archived) on the same bill, and on bills linked by `core.bill_relations` (`companion` is "Companion bill"; `similar` is "Close match") or `core.related_bills` ("Close match"). A pair is a flag when `isConflict` holds. Nothing goes stale when a position or a link changes, and no new table is needed. A workspace holds at most a few thousand positions, so the query is small; it reads only rows row-level security lets the reader see.
2. **"Differs" means opposite sides.** One client's positions on two linked bills flag only under the same rule as two clients: support against oppose. Support against strong support is not a conflict. The workspace's own position (no client) is never half of a flag.
3. **One flag per pair of positions.** A pair found through several links shows once, under the strongest reason (same bill, then companion, then close match), support side first.
4. **An acknowledgment is one `app.audit_log` row** (`action` `conflict.acknowledged`, `target_type` `conflict`), whose `target_id` names both positions and their grades. A changed grade is a new flag that waits for a new acknowledgment; the old row stays, as the log is append-only. Owners and admins acknowledge; the action checks the role again in the data layer.
5. **Who sees flags.** Owners, admins, and editors see every flag; viewers see them too. Only owners and admins see whether a flag is acknowledged, because only they can read the audit log (its policy). A client guest sees no flags at all: a flag names another client's position, and the check is the firm's own. Row-level security already keeps another client's positions from a guest; the guest rule is the second check.
6. **Where.** `/w/[ws]/conflicts` (in the folder tree under Workspace, on a plan with clients) is the list the spec calls "a settings list": bill, the two clients and their positions, the linked bill when there is one, why, and Acknowledge for admins, waiting flags first, 50 a page. The bill page shows the word "Conflict" beside each client position in a flag, and the client page says how many flags involve the client, each linking to the list.

## Consequence

- Each workspace bill page and client page runs one extra small query. The list page is not a dashboard (rule 25); it reads the same query.
- A flag cannot be dismissed for good: a changed position brings it back. That is the point of the check.
- When K-88b or a later task changes `app.positions`, the conflict query changes with it.
