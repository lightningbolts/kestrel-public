# 0798 Organize that always fits and labels that never overlap

- Date: 2026-12-19
- Task: K-895. Builds on K-891 / decision 0794 (the shared `lib/graph/` controls, Organize, and edge
  labels), K-892 / decision 0795 (the connections chips and scope), K-616 / decision 0642 (the law
  web force layout), K-576 / decision 0612 (the bill connections graph), and AGENTS.md section 8
  (stable layout, say it once, plain words).

## Context

Checked live 2026-12-19, after K-891 and K-892 deployed:

1. **Statute web, Expand all is broken.** The RCW expands to thousands of sections. K-891's organize
   puts each breadth-first ring on one circle whose radius grows with its node count, so the outer
   section ring lies far outside the view; even Fit at the minimum zoom (8%) shows only fans of
   hierarchy lines running off the canvas.
2. **Bill graph edge labels collide with node labels.** "Same subject", "Other state, 81%" and
   "Similar, 98%" sit on top of bill titles, and neighbouring titles overlap each other.
3. **Bill graph labels are not the generalized style.** Connections draws short pills ("71%",
   "88 bills"); the bill graph draws long phrases as bare text with no pill.

## Decision

1. **Organize keeps related parts together.** Single-root graphs retain the K-891 breadth-first
   rings and group, label and id order. Large levels fill concentric sub-rings. A code can have
   many roots. Each title gets a disc with siblings in consecutive angular slots. We pack those
   discs in rows sized for the canvas. Only hierarchy links determine ancestry. Cross-references
   remain visible. The statute web fits the packed positions without restarting the simulation,
   so cross-references cannot immediately pull the discs apart. Dragging and opening parts can
   still restart the simulation. Fit normally centres the bounds. At the 8% floor it centres
   the actual root, using the first title for a forest.
2. **Reserve measured text before drawing pills.** All three web canvases use `placeNodeLabels`.
   Centre, selection and hover have priority, followed by neighbours of an explicit focus and
   then other labels in id order within each priority. A label never moves off its own node:
   moved, an identifier would read as a neighbour's bill or cite. When its spot is taken, a title
   yields first, then the identifier is hidden.
   No focus rule forces an overlap. A 64 px grid indexes the reserved boxes. The edge placer
   checks the surviving lines, visible circles and earlier pills with the same grid. It tries
   all six positions before dropping a blocked pill, including a focused one.
3. **One edge-label style.** The bill graph's `edgeLabel` returns a short percent for a similarity
   edge and nothing for a numberless kind; the line style, legend, and side panel carry the kind.
   `drawEdgeLabelPill` in `lib/graph/edgeLabels.ts` draws every metric pill, shared by the bill graph
   and Connections, so "76%" looks like Connections' "71%". The bill graph keeps its existing line
   legend, so no second legend is added (say it once).

## Consequence

- The regression fixtures cover a 2,000-node tree, a 3,000-node forest and an asymmetric
  minimum-zoom fallback. The label benchmark includes 150 nodes and 300 candidate edges.
- Connections and the bill graph measure pills in the same font used to draw them. Existing
  legends and controls stay in place. On phones the bill page retains the K-603 list.
- The browser recorder clears on every frame and checks all text pairs after expansion and Fit.
  Its test-only rows are removed when the file finishes.
