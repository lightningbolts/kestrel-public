# 0651. A shared frame loads only the body

## Context

The workspace settings tabs (Members, Clients, Plan and billing, Your alerts, Slack) each drew the
whole page: the crumbs, the title, the plan line, and the tab row. Their `loading.tsx` sat above
all of that, so every tab click replaced the whole page with a full-page skeleton, then drew the
same head and tabs again. On 2026-12-07 the owner asked that only the part that changes load, and
that the rule hold across the site.

## Decision

- Pages that share a head and a tab row share one Next.js layout. The layout draws the head and
  the tabs; each page draws only its body. A layout stays on screen across its child pages, and
  the folder's `loading.tsx` sits inside the layout, so it draws a skeleton of the body alone
  (`TabBodySkeleton`).
- The tab row marks the current tab from the address, which changes as soon as a tab is clicked,
  so the new tab is marked before its body arrives.
- `lib/page-loading.ts` lists these frames (`SKELETON_FRAMES`). The click-time page skeleton
  (`PageLoading`) draws nothing for a move between two pages of one frame in one workspace; the
  frame's own `loading.tsx` handles it. Entering the frame from elsewhere still shows the page
  skeleton.
- The settings frame's title is one for all its tabs: "Members and settings" for an owner or
  admin, "Members" for other members, "Your alerts" for a client guest. Each tab's own heading
  names the tab, so the page no longer repeats "Plan and billing" as both title and heading. A
  tab's own lead line (Your alerts, Slack) moves into its body as a note.
- A new row of tabs between sibling pages follows the same pattern: a layout for the frame, a body
  skeleton in its `loading.tsx`, and an entry in `SKELETON_FRAMES`. Changes to one page's query (a
  filter, a sort, a pager) already redraw only their panel (decision 0463).

## Consequence

A settings tab switch keeps the head and tabs still and loads one query's worth of body. The
workspace is read once per visit to settings instead of on every tab.
