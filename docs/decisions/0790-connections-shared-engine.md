# 0790. The connections explorer shares the web engine

## Context

The universal connections explorer (`/connections`, K-884, decision 0787) drew its Web and Tree
views by computing a one-shot ring or tree layout on every repaint, with no force simulation and no
pointer interaction. A reader could not drag a node, pan the background, zoom, or expand a node in
place, so it felt static next to the statutes web (`StatuteWeb`, decision 0642) and the bill
connections graph (`BillGraph`, decision 0612), which already run a hand-written force layout in the
browser (`lib/statutes/webSim.ts`) and a Retina Canvas renderer.

## Decision

Rebuild the Web and Tree views of `ConnectionsExplorer` on the shared `webSim` engine, matching
`BillGraph`'s interaction model and look: drag a node to pin it while its neighbours follow, drag the
background to pan, wheel or pinch to zoom around the pointer, click a node to expand its connections
in place through `GET /api/connections`, double-click to open its page, fit-to-view, keyboard (`+`,
`-`, arrows, `0`), a Retina canvas, and a radial Tree view. Node colors read the existing theme
tokens: party colors for legislators (`--dem`, `--rep`, `--ind`), navy and amber only for support and
oppose positions, and the neutral `--s1`/`--s2`/`--s3`/`--muted` palette for bills, committees, and
statutes. Red and blue never mean anything but party (AGENTS.md section 8).

The shared engine stays untouched: the connections view adds two pure modules beside it
(`lib/connections/graphView.ts` for the cap, in-place merge, radial layout, sim building, and path
edges; `lib/connections/connectionCanvas.ts` for the renderer and hit-testing), exactly the way
`lib/bills/graphView.ts` and `lib/bills/billCanvas.ts` already do for the bill graph. The Table view,
the edge-group filters, and the two-entity shortest-path finder stay; a found path's edges are
highlighted in the web. The selected node keeps its side panel, now with its edges grouped by kind.

## Consequence

- Expanding a node fetches one cached public `/api/connections` request and merges in place, capped at
  `CONNECTION_NODE_CAP` (150) nodes with a note when the cap is reached.
- The page still shows the ruled table below the web, so a graph with fewer than 20 records keeps its
  table alongside (AGENTS.md section 8).
- `StatuteWeb`, `BillGraph`, and the existing K-884 and K-885 tests are unchanged; `webSim.ts` and
  `webCanvas.ts` need no generalization because the connections view supplies its own node radius,
  colors, and edge styles at its own layer.
