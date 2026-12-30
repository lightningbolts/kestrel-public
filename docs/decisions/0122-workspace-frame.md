# 0122 Workspace frame: sidebar, picker, and phone drawer

- Date: 2026-11-25
- Task: K-87 (findings F-32, F-40, N-13 of the 2026-11-25 user test)

## Context

The user test found three problems:

- A Free workspace's folder tree had neither the Dashboard nor Amendment drafts (F-32).
- The workspace picker had no account bar and no way back (F-40).
- The phone folder drawer had no Close button and no dialog role (N-13).

Design spec section 7 lists Amendment drafts in every folder tree and marks only Clients as
Firm-only. The spec does not say whether a plan without a feature should still show its link.

## Decision

1. **Dashboard and Amendment drafts on every plan.** Each page already names the plan that adds
   it: the dashboard has its plan note, and the drafts page has its empty state. A Free reader
   who follows the link finds the feature and how to upgrade. The dashboard worker computes Team and Firm
   workspaces only, so on another plan the dashboard shows its plan note alone, with no counts that
   would read as zero.
2. **One account bar.** `components/AccountBar.tsx` (search, Public site, Sign out) heads every
   workspace page and the picker. The picker also gets the breadcrumbs "Kestrel / Your
   workspaces", which give it the Back link of design spec section 4.
3. **The open drawer is a modal dialog.** At 640 px and below, with scripts on, the open drawer
   has `role="dialog"`, `aria-modal`, and a Close folders button at its top. When closed, and at
   desktop width, it stays the plain navigation landmark it was. If the page widens past 640 px while the drawer is
   open, the drawer closes, so no modal state or Tab trap stays on the inline tree. While it is
   open, the keyboard shortcuts stand down, as they do for any open dialog.

## Consequence

The tree shows the same groups on every plan except Clients, which needs the Firm plan.
Plan limits stay on the pages themselves.
