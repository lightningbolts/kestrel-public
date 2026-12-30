# 0794 Shared graph controls: Organize, Expand all, clean edge labels

- Date: 2026-12-19
- Task: K-891. Builds on K-616 / decision 0642 (the law web force layout), K-632 / decision 0612
  (the bill connections graph), K-889 / decision 0790 (the connections explorer on the shared
  engine), and AGENTS.md section 8 (say it once, stable layout, plain words).

## Context

Kestrel has three canvas graphs on one engine — the statutes web (`StatuteWeb`), the bill graph
(`BillGraph`) and the connections explorer (`/connections`). After Expand all (or a few single
expansions) the web becomes a tangle with no way to tidy it. Each component copied its own
zoom / fit / full-screen cluster, and edge metrics (similarity percent, shared-bill counts) showed
cleanly only on the bill graph; on connections they sat only in the side panel.

## Decision

1. **One shared module `apps/web/lib/graph/`.** `organize.ts` (`organizeLayout`) seeds a graph
   deterministically — the centre at the origin, every other node on a ring by breadth-first distance
   from the centre, ordered around each ring by `(group, label, id)` so a node's group sits together
   and the same graph always lands the same way; ring radius grows with ring size so no two seeded
   nodes sit closer than the sum of their radii. It is pure (returns positions; the caller unpins,
   reheats alpha 1, and fits once settled). Tree mode re-runs the component's radial tree layout.
   `edgeLabels.ts` (`placeEdgeLabels`) generalizes the bill graph's pill placement: it takes generic
   `{from,to,text,priority}` edges and placed node-label boxes and returns pills that never overlap a
   node label or each other, drawing focus edges first, then centre-touching edges, then the rest by
   priority; non-focus pills hide below a zoom threshold (0.6) and are capped (24). `GraphControls.tsx`
   is the shared zoom cluster (−, %, +, Fit, Organize, Full screen) with the same `law-web-zoom`
   classes, a fixed tabular-figures percent readout, and Organize disabled under three nodes.
2. **Organize in all three graphs.** Pressing Organize unpins every node, seeds the layout, reheats,
   and fits once settled; the `o` key triggers it on the focused canvas. `prefers-reduced-motion`
   runs the ticks synchronously off-screen (as the first load already does) instead of animating.
3. **Auto-organize after Expand all.** `StatuteWeb` and `BillGraph` already had Expand all; after its
   nodes arrive they organize once. `ConnectionsExplorer` gains Expand all beside Collapse all: it
   expands every visible node not yet expanded in batches of 3, bounded by `CONNECTION_NODE_CAP` with
   the existing "+N more" note, then organizes once. A plain single-node expand still settles locally.
4. **Connections edge labels.** `connectionEdgeLabelText(edge)` is one function per edge kind:
   similar/policy edges show their percent, co-sponsor overlap its bill count, and committee, sponsor,
   statute, and companion edges show no pill (the side panel and legend cover them). The bill graph
   keeps its halo labels via the same placer (`placeBillEdgeLabels` is now a thin adapter).

## Consequence

- One code path for the zoom cluster and edge-label placement; the bill graph's existing tests still
  pass through the shared placer.
- Organize is deterministic and reduced-motion-safe, and the connections web finally carries its
  numbers on the line.
- `webSim.ts` and `webCanvas.ts` stay untouched; the connections and bill renderers supply their own
  radii, colors, and edge styles at their own layers, exactly as decision 0790 intended.
