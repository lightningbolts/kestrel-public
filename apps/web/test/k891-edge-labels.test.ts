// K-891 (decision 0794): the shared edge-label placer never overlaps pills or node labels, lets a
// focused node's labels win, honours the zoom threshold and cap, and stays fast enough to run every
// frame (150 nodes / 300 edges well under 2 ms).
import { describe, expect, it } from "vitest";
import { placeEdgeLabels, type EdgeLabelBox, type EdgeLabelInput } from "@/lib/graph/edgeLabels";
import type { SimNode, View } from "@/lib/statutes/webSim";

function simNode(id: string, x: number, y: number, r = 10): SimNode {
  return { id, x, y, vx: 0, vy: 0, r, fx: null, fy: null };
}

function overlap(a: EdgeLabelBox, b: EdgeLabelBox, pad: number): boolean {
  return !(
    a.right + pad < b.left ||
    a.left - pad > b.right ||
    a.bottom + pad < b.top ||
    a.top - pad > b.bottom
  );
}

const VIEW: View = { x: 0, y: 0, k: 1 };

describe("placeEdgeLabels (K-891)", () => {
  it("returns pills that never overlap each other or a node label box", () => {
    const nodes: SimNode[] = [];
    const edges: EdgeLabelInput[] = [];
    // 12 nodes around a circle, a dense web of 30 edges between them.
    for (let i = 0; i < 12; i++) {
      const angle = (i / 12) * Math.PI * 2;
      nodes.push(simNode(`n${i}`, Math.cos(angle) * 220, Math.sin(angle) * 220));
    }
    let k = 0;
    for (let i = 0; i < 12; i++) {
      for (let j = i + 1; j < 12; j++) {
        if (k++ >= 30) break;
        edges.push({ key: `${i}|${j}`, from: `n${i}`, to: `n${j}`, text: `${40 + k}%`, priority: k });
      }
      if (k > 30) break;
    }

    const nodeBoxes: EdgeLabelBox[] = nodes.map((n) => ({
      left: n.x - n.r - 4,
      right: n.x + n.r + 4,
      top: n.y - n.r - 4,
      bottom: n.y + n.r + 24,
    }));

    const sim = new Map(nodes.map((n) => [n.id, n]));
    const placed = placeEdgeLabels(edges, sim, VIEW, { nodeBoxes, measureWidth: (t) => t.length * 6 });

    expect(placed.length).toBeGreaterThan(0);
    for (let i = 0; i < placed.length; i++) {
      for (let j = i + 1; j < placed.length; j++) {
        expect(overlap(placed[i]!.box, placed[j]!.box, 4)).toBe(false);
      }
    }
    for (const p of placed) {
      for (const nb of nodeBoxes) {
        expect(overlap(p.box, nb, 2)).toBe(false);
      }
    }
  });

  it("always shows a focused node's edge labels, even in a dense cluster", () => {
    const nodes: SimNode[] = [];
    const edges: EdgeLabelInput[] = [];
    // A star: the centre "c" and 30 spokes that all converge, plus the focused pair that must win.
    nodes.push(simNode("c", 0, 0, 14));
    for (let i = 0; i < 30; i++) {
      const angle = (i / 30) * Math.PI * 2;
      nodes.push(simNode(`s${i}`, Math.cos(angle) * 260, Math.sin(angle) * 260));
      edges.push({ key: `c|s${i}`, from: "c", to: `s${i}`, text: `${i}%`, priority: i });
    }
    // A focused edge (to node "focus") that overlaps the same crowded midpoint.
    edges.push({ key: "c|focus", from: "c", to: "focus", text: "focus", priority: 1 });
    nodes.push(simNode("focus", 130, 0));
    const sim = new Map(nodes.map((n) => [n.id, n]));

    const placed = placeEdgeLabels(edges, sim, VIEW, {
      focusKeys: new Set(["focus"]),
      centerKey: "c",
      cap: 5,
      measureWidth: (t) => t.length * 6,
    });

    expect(placed.some((p) => p.key === "c|focus")).toBe(true);
    // Cap applies only to the non-focus labels.
    expect(placed.filter((p) => !p.hot).length).toBeLessThanOrEqual(5);
  });

  it("hides non-focus labels below the zoom threshold but keeps focused ones", () => {
    const sim = new Map<string, SimNode>([
      ["a", simNode("a", 0, 0)],
      ["b", simNode("b", 200, 0)],
      ["c", simNode("c", 0, 200)],
    ]);
    const edges: EdgeLabelInput[] = [
      { key: "ab", from: "a", to: "b", text: "plain", priority: 1 },
      { key: "ac", from: "a", to: "c", text: "focused", priority: 1 },
    ];
    const zoomedOut: View = { x: 0, y: 0, k: 0.4 };
    const placed = placeEdgeLabels(edges, sim, zoomedOut, { focusKeys: new Set(["c"]), measureWidth: (t) => t.length * 6 });
    expect(placed.some((p) => p.key === "ac")).toBe(true);
    expect(placed.some((p) => p.key === "ab")).toBe(false);
  });

  it("places 150 nodes and 300 edges in under 2 ms", () => {
    const nodes: SimNode[] = [];
    const edges: EdgeLabelInput[] = [];
    for (let i = 0; i < 150; i++) {
      const angle = (i / 150) * Math.PI * 2;
      const radius = 300 + (i % 5) * 80;
      nodes.push(simNode(`n${i}`, Math.cos(angle) * radius, Math.sin(angle) * radius));
    }
    for (let i = 0; i < 300; i++) {
      const a = i % 150;
      const b = (i * 7 + 13) % 150;
      if (a === b) continue;
      edges.push({ key: `e${i}`, from: `n${a}`, to: `n${b}`, text: `${i % 99}%`, priority: i });
    }
    const sim = new Map(nodes.map((n) => [n.id, n]));

    // The best of five: one timing on a busy CI machine measures the machine (6.2 ms on 2026-12-22).
    let placed: ReturnType<typeof placeEdgeLabels> = [];
    let elapsed = Infinity;
    for (let run = 0; run < 5; run++) {
      const start = performance.now();
      placed = placeEdgeLabels(edges, sim, VIEW, { measureWidth: (t) => t.length * 6 });
      elapsed = Math.min(elapsed, performance.now() - start);
    }

    expect(placed.length).toBeGreaterThan(0);
    expect(elapsed).toBeLessThan(2);
  });
});
