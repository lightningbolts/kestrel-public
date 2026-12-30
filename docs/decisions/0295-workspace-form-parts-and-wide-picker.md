# 0295 Workspace forms share one set of parts, and the workspace picker is wide

## Context

On 2026-11-28 the owner found the workspace's settings pages badly formatted, members and settings worst: labels, inputs, and buttons stacked with no shared spacing; the role menu sat beside a separate Change role button in every row; tables had no column heads; the clients list was a bare bullet list; the domain-joining and billing blocks used different containers from the rest. Each page built its forms by hand, so no two looked alike. The owner also asked that the workspace picker (`/w`) be as wide as the footer and most content; the design spec had it at the 820 px reading width.

## Decision

- `apps/web/components/Form.tsx` holds the workspace's form parts: `Field` (label, control, help line, error line), `CheckField`, `FormBox` (one box; fields, optionally in two columns that fold to one at 640 px; then the buttons on one row under a rule), `BoxFoot` (a one-line form under a table in the same box, so no box sits in a box), `Initials`, and `SettingsTabs`.
- The three settings pages (Members and settings, Your alerts, Slack) share a tab row under the page head. A client guest, who sees only Your alerts, gets no tab row.
- Every list on those pages is a table with column heads in one box. A member's role menu submits on a choice; a Change role button stands in for readers without scripts (decision 0067). Remove, Resend, Revoke, and Turn off are small buttons; the ones that take something away use the `danger` style.
- Every section uses `Section` from `PageShell`, so its heading and count sit above its box. The billing section's anchor is now `#billing`.
- The workspace picker uses the wide width. The account page keeps the reading width under its own entry in `lib/page-widths.ts`. The design spec's width table says so.

## Consequence

A new workspace form takes the parts above instead of hand-written fields, so its spacing and button row match. Links to `settings#billing-head` now point to `settings#billing`. The picker's workspace cards fill more columns on a wide screen.

## Exception: Click Platforms on Firm for testing

On 2026-11-28 the owner approved one hand edit of production, an exception to rule 20: `update app.workspaces set plan = 'firm'` for the `click-platforms` workspace, which had no billing row. It lets the owner test the Firm features (clients, client guests, Slack, scheduled reports). The workspace has no Stripe subscription, so Plan and billing says "No subscription", and a Stripe event for this workspace would set its plan again. Nothing else was changed.
