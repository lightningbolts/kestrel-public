// K-891 (decision 0794): organizeLayout seeds the three shared-canvas graphs deterministically so
// Organize (and auto-organize after Expand all) untangles a web the same way every time.
import { describe, expect, it } from "vitest";
import { organizeLayout, type OrganizeNode } from "@/lib/graph/organize";

function node(id: string, r: number, group: string, label = id): OrganizeNode {
  return { id, r, group, label };
}

/** Ring-1 ids ordered by their angle from the centre, and their groups in that order. */
function ringGroups(positions: Map<string, { x: number; y: number }>, ids: string[]): string[] {
  return ids
    .map((id) => ({ id, p: positions.get(id) }))
    .filter((x): x is { id: string; p: { x: number; y: number } } => Boolean(x.p))
    .sort((a, b) => Math.atan2(a.p.y, a.p.x) - Math.atan2(b.p.y, b.p.x))
    .map((x) => x.id);
}

function hasContiguousRuns(ids: string[], groupOf: (id: string) => string): boolean {
  // In a circular ordering, each group sits in one run exactly when the number of group changes
  // around the whole circle equals the number of distinct groups.
  const groups = ids.map(groupOf);
  const distinct = new Set(groups).size;
  let transitions = 0;
  for (let i = 0; i < groups.length; i++) {
    if (groups[i] !== groups[(i + 1) % groups.length]) transitions++;
  }
  return transitions === distinct;
}

describe("organizeLayout (K-891)", () => {
  it("is deterministic: the same input yields identical positions", () => {
    const nodes = [
      node("c", 14, "center"),
      node("a", 10, "X"),
      node("b", 10, "X"),
      node("d", 8, "Y"),
      node("e", 8, "Y"),
    ];
    const links = [
      { source: "c", target: "a" },
      { source: "c", target: "b" },
      { source: "c", target: "d" },
      { source: "c", target: "e" },
      { source: "a", target: "d" },
    ];
    const first = organizeLayout(nodes, links, "c");
    const second = organizeLayout(nodes, links, "c");
    expect(first.size).toBe(second.size);
    for (const [id, p] of first) {
      expect(second.get(id)).toEqual(p);
    }
  });

  it("places the centre at the origin", () => {
    const positions = organizeLayout([node("c", 14, "center"), node("a", 10, "X")], [{ source: "c", target: "a" }], "c");
    expect(positions.get("c")).toEqual({ x: 0, y: 0 });
  });

  it("keeps BFS ring 1 nodes closer to the centre than ring 2 nodes", () => {
    const nodes = [
      node("c", 14, "center"),
      node("r1", 10, "X"),
      node("r2", 10, "Y"),
    ];
    const links = [
      { source: "c", target: "r1" },
      { source: "r1", target: "r2" },
    ];
    const positions = organizeLayout(nodes, links, "c");
    const r1 = positions.get("r1")!;
    const r2 = positions.get("r2")!;
    expect(Math.hypot(r1.x, r1.y)).toBeLessThan(Math.hypot(r2.x, r2.y));
  });

  it("keeps each group contiguous around a ring", () => {
    const ids = ["a1", "a2", "b1", "b2", "c1", "c2"];
    const groupOf = (id: string) => (id.startsWith("a") ? "A" : id.startsWith("b") ? "B" : "C");
    const nodes = [
      node("c", 14, "center"),
      ...ids.map((id) => node(id, 9, groupOf(id), id)),
    ];
    const links = ids.map((id) => ({ source: "c", target: id }));
    const positions = organizeLayout(nodes, links, "c");
    const ordered = ringGroups(positions, ids);
    expect(ordered).toHaveLength(6);
    expect(hasContiguousRuns(ordered, groupOf)).toBe(true);
  });

  it("never seeds two nodes closer than the sum of their radii", () => {
    // A mix of radii and a couple of disconnected nodes (they land on ring 1) must still clear.
    const nodes = [
      node("c", 14, "center"),
      node("a", 10, "X"),
      node("b", 22, "X"),
      node("d", 8, "Y"),
      node("e", 12, "Y"),
      node("f", 18, "Z"),
      node("g", 8, "Z"),
      node("h", 8, "W"),
    ];
    const links = [
      { source: "c", target: "a" },
      { source: "c", target: "b" },
      { source: "a", target: "d" },
      { source: "b", target: "e" },
      { source: "d", target: "f" },
      { source: "e", target: "g" },
      // h is disconnected
    ];
    const positions = organizeLayout(nodes, links, "c");
    const list = nodes.map((n) => ({ n, p: positions.get(n.id)! }));
    for (let i = 0; i < list.length; i++) {
      for (let j = i + 1; j < list.length; j++) {
        const a = list[i]!;
        const b = list[j]!;
        const d = Math.hypot(a.p.x - b.p.x, a.p.y - b.p.y);
        expect(d).toBeGreaterThanOrEqual(a.n.r + b.n.r);
      }
    }
  });
});
