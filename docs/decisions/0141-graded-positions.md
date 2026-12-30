# 0141 Graded positions on a bill

Date: 2026-11-26

## Context

`app.watchlist_items.position` holds one of support, oppose, monitor, or amend (spec sections 4 and 6). The owner asked for finer controls when an organization takes a position on a bill. K-88 listed the open questions, and the owner answered them on 2026-11-26.

## Decision

1. **Scale.** Positions come from one fixed scale, the same in every workspace:
   - strong support
   - support
   - support if amended
   - neutral
   - concerns
   - oppose unless amended
   - oppose
   - strong oppose
   - monitor

   `amend` maps to support if amended when existing rows are migrated. The step names are fixed. A workspace may attach its own tags (for example "Priority" or "Coalition") and free-text notes to a position, but it may not rename the steps.
2. **Per client.** A position is held per client on a bill, so a firm can record that one client supports a bill and another opposes it. A workspace with no clients holds one position for the workspace.
3. **What a position carries:**
   - the grade;
   - a short reason;
   - the as-of date and who set it, with every change written to `app.audit_log` as history;
   - for the two conditional grades, the condition in words and an optional link to a K-17 amendment draft;
   - the bill version it applies to. When a new version is adopted, the position is flagged for review. It is not changed automatically.
4. **Look.**
   - Support grades are shades of navy, darkest for strong support and lightest for support if amended.
   - Oppose grades are shades of amber in the same order.
   - Neutral, concerns, and monitor are gray.
   - Every mark also shows its word, never color alone. The party-color rule in AGENTS.md section 8 is unchanged.
5. **Conflicts (K-62).** Any support grade, including support if amended, against any oppose grade, including oppose unless amended, on the same or a linked bill is a conflict. Neutral, concerns, and monitor never conflict.
6. **Where it shows.**
   - Email and Slack alerts, for example "Your position: Oppose unless amended for Washington Nurses".
   - Client reports, with the grade and the reason.
   - The reply-by-email commands of K-79 and K-80, for example "Position: support if amended".
   - The official comment flow, where it preselects the stance. Positions still never show on public pages (design spec section 10).

## Consequence

- Spec sections 4 and 6, the design spec, and `packages/schema/schema.sql` change in the K-88 build pull request. Until then the spec's four values stand. The new values stay `text` with a `CHECK` (AGENTS.md rule 27).
- Positions probably move from `app.watchlist_items` to their own `app` table keyed by item and client, with `workspace_id` and row-level security (rule 15). The build pull request decides the exact shape.
- K-62's conflict rule, the toast text ("Position set to support if amended"), alert and report text, and the bot command grammar all follow this list.
