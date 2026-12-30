// K-895 (decision 0798): a large ring must not grow one giant circle. organizeLayout packs a ring
// too large for a single circle as concentric sub-rings, so the extent grows with the square root
// of the node count and the whole web fits the canvas at the statute web's minimum zoom.
import { describe, expect, it } from "vitest";
import { organizeLayout, type OrganizeLink, type OrganizeNode } from "@/lib/graph/organize";
import { fitView, nodeRadius, ZOOM_MIN } from "@/lib/statutes/webSim";

function buildTree(): { nodes: OrganizeNode[]; links: OrganizeLink[] } {
  const nodes: OrganizeNode[] = [{ id: "root", r: 14, group: "title", label: "root" }];
  const links: OrganizeLink[] = [];
  const TITLES = 60;
  for (let t = 0; t < TITLES; t++) {
    const id = `title-${t}`;
    nodes.push({ id, r: 10, group: "title", label: id });
    links.push({ source: "root", target: id });
  }
  const SECTIONS = 2000 - 1 - TITLES;
  for (let s = 0; s < SECTIONS; s++) {
    const id = `section-${s}`;
    nodes.push({ id, r: 4.5, group: "section", label: id });
    links.push({ source: `title-${s % TITLES}`, target: id });
  }
  return { nodes, links };
}

describe("organizeLayout fits large graphs (K-895)", () => {
  it("packs a 2,000-node tree so every node fits a 1,000×600 canvas at minimum zoom", () => {
    const { nodes, links } = buildTree();
    const positions = organizeLayout(nodes, links, "root");
    expect(positions.size).toBe(2000);
    expect(positions.get("root")).toEqual({ x: 0, y: 0 });

    // Every node is on-screen after a Fit on a 1,000×600 canvas, and the zoom never drops below
    // the minimum (the statute web's 8%).
    const view = fitView([...positions.values()].map((p) => ({ x: p.x, y: p.y })), 1000, 600, 48);
    for (const p of positions.values()) {
      const sx = p.x * view.k + view.x;
      const sy = p.y * view.k + view.y;
      expect(sx).toBeGreaterThanOrEqual(48);
      expect(sx).toBeLessThanOrEqual(1000 - 48);
      expect(sy).toBeGreaterThanOrEqual(48);
      expect(sy).toBeLessThanOrEqual(600 - 48);
    }
  });

  it("keeps the extent square-root bound: a 2,000-node ring stays far smaller than the linear circle", () => {
    const { nodes, links } = buildTree();
    const positions = organizeLayout(nodes, links, "root");
    let maxRadius = 0;
    for (const p of positions.values()) maxRadius = Math.max(maxRadius, Math.hypot(p.x, p.y));
    // The old linear layout put 1,939 sections on one circle at ~6,482 world units. A square-root
    // disc holds them within ~800; the bound below is generous but still far from linear.
    expect(maxRadius).toBeLessThan(2000);
  });

  it("is deterministic for 2,000 nodes", () => {
    const { nodes, links } = buildTree();
    const first = organizeLayout(nodes, links, "root");
    const second = organizeLayout(nodes, links, "root");
    expect(first.size).toBe(second.size);
    for (const [id, p] of first) expect(second.get(id)).toEqual(p);
  });

  it("organizes 2,000 nodes in under 100 ms", () => {
    const { nodes, links } = buildTree();
    const start = performance.now();
    organizeLayout(nodes, links, "root");
    const elapsed = performance.now() - start;
    expect(elapsed).toBeLessThan(100);
  });
});

it("keeps each title's chapters and sections together at the 3,000-node canvas cap", () => {
  const nodes: OrganizeNode[] = [];
  const links: OrganizeLink[] = [];
  const roots = Array.from({ length: 60 }, (_, i) => `RCW ${i + 1}`);
  for (const title of roots) {
    nodes.push({ id: title, label: title, group: "title", r: nodeRadius(900, false) });
    for (let c = 0; c < 7; c++) {
      const chapter = `${title}.${c}`;
      nodes.push({ id: chapter, label: chapter, group: "chapter", r: nodeRadius(120, false) });
      links.push({ source: title, target: chapter });
      for (let s = 0; s < 6; s++) {
        const id = `${chapter}.${s}`;
        nodes.push({ id, label: id, group: "section", r: nodeRadius(0, true) });
        links.push({ source: chapter, target: id });
      }
    }
  }
  const start = performance.now();
  const positions = organizeLayout(nodes, links, roots[0]!, { forestAspect: 1000 / 600 });
  expect(performance.now() - start).toBeLessThan(100);
  expect(positions.size).toBe(3000);
  expect(organizeLayout(nodes, links, roots[0]!, { forestAspect: 1000 / 600 })).toEqual(positions);
  const view = fitView([...positions.values()], 1000, 600, 24);
  expect(view.k).toBeGreaterThan(ZOOM_MIN);
  for (const { source, target } of links) {
    const a = positions.get(source)!;
    const b = positions.get(target)!;
    expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeLessThan(350);
  }
});

it("centres the actual root after an asymmetric layout exceeds minimum zoom", () => {
  const root = { x: 410, y: -230 };
  const view = fitView([{ x: -50000, y: 0 }, root], 1000, 600, 24, root);
  expect(view.k).toBe(ZOOM_MIN);
  expect(root.x * view.k + view.x).toBe(500);
  expect(root.y * view.k + view.y).toBe(300);
});

describe("webTree (K-895)", () => {
  it("keeps a root's child count when the subtree repeats the root", async () => {
    const { webTree } = await import("@/lib/statutes/views");
    const base = { level: "title", heading: "T", sectionCount: 0, bills: 0, parentCite: null };
    const root = { ...base, cite: "RCW 21", children: 33 } as never;
    const again = { ...base, cite: "RCW 21" } as never;
    const chapter = { ...base, cite: "RCW 21.01", level: "chapter", parentCite: "RCW 21" } as never;
    const tree = webTree("wa", [root], [again, chapter]);
    expect(tree.roots[0]!.children).toBe(33);
    expect(tree.children["RCW 21"]!.map((n) => n.cite)).toEqual(["RCW 21.01"]);
  });
});

describe("fitView insets (K-895)", () => {
  it("keeps every point clear of the toolbar band above and the legend band below", () => {
    const points = [{ x: -500, y: -300 }, { x: 500, y: 300 }, { x: 0, y: 0 }];
    const W = 768;
    const H = 640;
    const pad = { x: 24, top: 72, bottom: 52 };
    const view = fitView(points, W, H, pad);
    for (const p of points) {
      const sy = p.y * view.k + view.y;
      const sx = p.x * view.k + view.x;
      expect(sy).toBeGreaterThanOrEqual(pad.top - 0.5);
      expect(sy).toBeLessThanOrEqual(H - pad.bottom + 0.5);
      expect(sx).toBeGreaterThanOrEqual(pad.x - 0.5);
      expect(sx).toBeLessThanOrEqual(W - pad.x + 0.5);
    }
  });
});
