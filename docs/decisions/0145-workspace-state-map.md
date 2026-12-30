# 0145 Workspace map of tracked bills by state

- Date: 2026-11-26
- Task: K-100

## Context

The owner asked for a MapLibre GL map on the workspace dashboard, like the public dashboards' map, showing the workspace's watched bills by state (2026-11-26). Spec section 7 lists the workspace dashboard panels as tables only and gives no map. Several rules bear on it:

- AGENTS.md rule 25: the dashboard reads precomputed tables.
- Rule 15 and decision 0021: workspace panels live in `app` under `app.can_read`, so a client guest sees only their client.
- AGENTS.md section 8: the 20-bill chart rule, and "every number links to the bills behind it".
- The design spec, "Geographic map": the `--s1` to `--s4` scale and a table under every map.

## Decision

- **New panel.** The insights job writes a sixth panel, `states`, to `app.ws_panels`. It has one row per legislature and position: `{abbr, name, position, bill_ids, moved_bill_ids}`. Like the other panels, it is written once per client, with a null client for bills that have none. Drizzle migration 0011 widens `ws_panels_panel_check` to allow it.
- **Merging.** The web app merges the rows into one row per legislature, counting each bill once (`mergeStates`). Congress comes first, then the states by name.
- **What the map shows.** The map is `components/map/WorkspaceMap.tsx`. It reuses the public map's tiles, style (`lib/map/style.ts`), bins, and legend words, and runs no query.
  - It has two modes: "Tracked bills", and bills that moved forward in the last 7 days (the same "moved" set the pipeline and scoreboard use).
  - Each state is shaded on `--s1` to `--s4` in four whole-number steps. With small counts there are fewer steps, placed at the dark end, so the largest count is always `--s4`. A count of 0 is unshaded.
  - Party colors are never used.
  - Selecting a state opens the bills behind its count. Congress is not a shape, so it appears in the table only.
- **The table.** A table under the map lists every legislature: tracked, one column per position held, and moved forward. Every count links to `/w/<ws>/insights/bills?panel=state&state=<abbr>`, with `position` and `moved` when they apply. That page reads the ids from the same rows. The table is the keyboard and screen-reader path, and it is the whole view without tiles or WebGL.
- **The 20-bill rule.** The rule applies to the whole map: with fewer than 20 distinct tracked bills across legislatures, the map is not drawn and the table stands alone. Unlike the public map's per-state rule, a state with fewer than 20 bills is still shaded. The public figures are rates and medians, which are noisy on few bills. A workspace count is exact, and per-state cutoffs would leave almost every workspace's map blank.
- **Wording.** The map's words are Neon's (Gemini), applied verbatim, in `lib/map/workspace-copy.ts`.

## Consequence

- A workspace sees where its tracked bills are without leaving the dashboard, from the same precomputed rows as the other panels, under the same row-level security.
- The first insights run after the deploy fills the panel. Until then it says "Not counted yet", like any panel the job has not written.
- The position columns follow the fixed scale (decision 0141). A position from before K-88 still shows, after the scale's positions.
- The spec's section 7 workspace table does not list the map. This decision records it, and a spec update can fold it in.
