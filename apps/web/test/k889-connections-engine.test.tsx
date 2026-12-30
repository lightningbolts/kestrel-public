// K-889 (decision 0790): the universal connections explorer rebuilt on the shared web engine.
// Unit-tests the pure view helpers (sim build, in-place merge, path-edge highlight, node colors)
// and the interaction model (drag pins a node, wheel zooms around the pointer, 0 fits,
// double-click navigates), the way k576-bill-graph and k616-law-web test theirs.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ConnectionsExplorer } from "@/components/ConnectionsExplorer";
import type { ConnectionEdge, ConnectionEdgeKind, ConnectionNode, ConnectionPathStep, ConnectionsGraph } from "@/lib/data/connections";
import {
  CONNECTION_NODE_CAP,
  buildConnectionsSim,
  capConnectionsGraph,
  connectionEdgeKey,
  connectionPathEdges,
  filterConnectionsGraph,
  mergeConnectionsGraph,
  radialConnectionsLayout,
} from "@/lib/connections/graphView";
import { boxesOverlap, connectionNodeFill, drawConnectionFrame, hitTestConnection, labelOrder, truncateLabel } from "@/lib/connections/connectionCanvas";
import { compileLinks, coolAlpha, fitView, simTickCompiled, zoomAt, type SimNode } from "@/lib/statutes/webSim";

const BILL_A = "01900000-0000-7000-8000-000000000001";
const BILL_B = "01900000-0000-7000-8000-000000000002";
const PERSON = "01900000-0000-7000-8000-000000000003";
const STATUTE = "01900000-0000-7000-8000-000000000004";

function billNode(id: string, label: string, extra: Partial<ConnectionNode> = {}): ConnectionNode {
  return { key: `bill:${id}`, id, kind: "bill", label, sublabel: "A bill", href: `/bills/wa/2025-26/${label.toLowerCase().replace(/\s+/g, "-")}`, ...extra };
}

const CENTER = billNode(BILL_A, "WA HB 1427", { position: "support", direction: "expands" });

const SAMPLE_GRAPH: ConnectionsGraph = {
  center: CENTER,
  nodes: [
    CENTER,
    billNode(BILL_B, "OR HB 2100", { direction: "expands" }),
    {
      key: `person:${PERSON}`,
      id: PERSON,
      kind: "person",
      label: "Jane Doe",
      sublabel: "D-43",
      href: `/people/${PERSON}`,
      party: "dem",
    },
    {
      key: `statute:${STATUTE}`,
      id: STATUTE,
      kind: "statute",
      label: "19.65.010",
      sublabel: "Clean Energy Standards",
      href: `/law/wa/19.65.010`,
    },
  ],
  edges: [
    { from: `bill:${BILL_A}`, to: `bill:${BILL_B}`, kind: "policy_same", label: "Other state, 86%, both expands", similarity: 0.86 },
    { from: `bill:${BILL_A}`, to: `person:${PERSON}`, kind: "sponsor", label: "Primary sponsor" },
    { from: `bill:${BILL_A}`, to: `statute:${STATUTE}`, kind: "statute", label: "Amends statute" },
  ],
  asOf: "2026-12-18T00:00:00.000Z",
};

describe("connections sim and merge (K-889)", () => {
  it("builds sim nodes and links from a ConnectionsGraph without duplicates", () => {
    const { nodes, links } = buildConnectionsSim(SAMPLE_GRAPH, `bill:${BILL_A}`);
    expect(nodes).toHaveLength(4);
    expect(nodes.map((n) => n.id).sort()).toEqual(SAMPLE_GRAPH.nodes.map((n) => n.key).sort());

    const center = nodes.find((n) => n.id === `bill:${BILL_A}`)!;
    const other = nodes.find((n) => n.id === `bill:${BILL_B}`)!;
    expect(center.r).toBeGreaterThan(other.r);

    // Direct structural links (sponsor, statute) are "tree" springs; similarity is "ref".
    expect(links).toHaveLength(3);
    expect(links.find((l) => l.source === `bill:${BILL_A}` && l.target === `person:${PERSON}`)!.kind).toBe("tree");
    expect(links.find((l) => l.source === `bill:${BILL_A}` && l.target === `statute:${STATUTE}`)!.kind).toBe("tree");
    expect(links.find((l) => l.source === `bill:${BILL_A}` && l.target === `bill:${BILL_B}`)!.kind).toBe("ref");
  });

  it("merges an expanded neighbourhood without duplicating nodes or edges", () => {
    const incoming: ConnectionsGraph = {
      center: billNode(BILL_B, "OR HB 2100"),
      nodes: [
        billNode(BILL_B, "OR HB 2100"),
        billNode(BILL_A, "WA HB 1427"),
        { key: `person:${PERSON}`, id: PERSON, kind: "person", label: "Jane Doe", sublabel: "D-43", href: `/people/${PERSON}`, party: "dem" },
      ],
      edges: [
        { from: `bill:${BILL_B}`, to: `bill:${BILL_A}`, kind: "policy_same", label: "Other state, 86%, both expands", similarity: 0.86 },
        { from: `bill:${BILL_B}`, to: `person:${PERSON}`, kind: "sponsor", label: "Primary sponsor" },
      ],
      asOf: "2026-12-18T00:00:00.000Z",
    };

    const merged = mergeConnectionsGraph(SAMPLE_GRAPH, incoming, CONNECTION_NODE_CAP);
    // No duplicates: the shared bill, the shared person, and the existing center stay one copy each.
    expect(merged.nodes.map((n) => n.key).filter((k) => k === `bill:${BILL_A}`)).toHaveLength(1);
    expect(merged.nodes.map((n) => n.key).filter((k) => k === `person:${PERSON}`)).toHaveLength(1);
    // The incoming node was added, and the shared edge merged to one.
    expect(merged.nodes.some((n) => n.key === `bill:${BILL_B}`)).toBe(true);
    const simEdges = merged.edges.filter((e) => e.kind === "policy_same" || e.kind === "similar");
    expect(simEdges).toHaveLength(1);
    expect(merged.capped).toBe(false);
  });

  it("caps a graph in breadth-first order and keeps the center first", () => {
    const nodes = [CENTER];
    const edges: ConnectionEdge[] = [];
    for (let i = 0; i < 160; i++) {
      const key = `bill:00000000-0000-7000-8000-${String(i).padStart(12, "0")}`;
      nodes.push(billNode(`00000000-0000-7000-8000-${String(i).padStart(12, "0")}`, `HB ${2000 + i}`));
      edges.push({ from: `bill:${BILL_A}`, to: key, kind: "similar", label: "Similar" });
    }
    const capped = capConnectionsGraph(`bill:${BILL_A}`, nodes, edges, CONNECTION_NODE_CAP);
    expect(capped.nodes).toHaveLength(CONNECTION_NODE_CAP);
    expect(capped.nodes[0]!.key).toBe(`bill:${BILL_A}`);
    expect(capped.capped).toBe(true);
  });

  it("marks exactly the path edges, not the other edges", () => {
    const via1: ConnectionEdge = { from: `bill:${BILL_A}`, to: `person:${PERSON}`, kind: "sponsor", label: "Primary sponsor" };
    const via2: ConnectionEdge = { from: `person:${PERSON}`, to: `statute:${STATUTE}`, kind: "committee_member", label: "Member" };
    const steps: ConnectionPathStep[] = [
      { node: CENTER },
      { node: { key: `person:${PERSON}`, id: PERSON, kind: "person", label: "Jane Doe", sublabel: "D-43", href: `/people/${PERSON}`, party: "dem" }, via: via1 },
      { node: { key: `statute:${STATUTE}`, id: STATUTE, kind: "statute", label: "19.65.010", sublabel: "", href: "/law/wa/19.65.010" }, via: via2 },
    ];
    const keys = connectionPathEdges(steps);
    expect(keys.size).toBe(2);
    expect(keys.has(connectionEdgeKey(via1))).toBe(true);
    expect(keys.has(connectionEdgeKey(via2))).toBe(true);
    expect(keys.has(connectionEdgeKey({ from: `bill:${BILL_A}`, to: `bill:${BILL_B}`, kind: "policy_same" }))).toBe(false);
  });

  it("places the radial tree with the center in the middle", () => {
    const pts = radialConnectionsLayout(`bill:${BILL_A}`, SAMPLE_GRAPH.nodes, SAMPLE_GRAPH.edges);
    expect(pts.get(`bill:${BILL_A}`)).toMatchObject({ ring: 0, x: 450, y: 280 });
    for (const [key, p] of pts) {
      if (key === `bill:${BILL_A}`) continue;
      expect(Math.hypot(p.x - 450, p.y - 280)).toBeGreaterThan(0);
    }
  });
});

describe("filtered graph, cap count, and per-edge path keys (K-889)", () => {
  it("removes orphaned nodes when their edge group is disabled, keeping the center", () => {
    const filtered = filterConnectionsGraph(SAMPLE_GRAPH, new Set<ConnectionEdgeKind>(["policy_same", "statute"]));
    expect(filtered.edges.some((e) => e.kind === "sponsor")).toBe(false);
    expect(filtered.nodes.some((n) => n.key === `person:${PERSON}`)).toBe(false);
    expect(filtered.nodes.some((n) => n.key === `bill:${BILL_A}`)).toBe(true);
    expect(filtered.nodes.some((n) => n.key === `bill:${BILL_B}`)).toBe(true);
  });

  it("reports the omitted count when capping and merging", () => {
    const nodes = [CENTER];
    const edges: ConnectionEdge[] = [];
    for (let i = 0; i < 160; i++) {
      const key = `bill:00000000-0000-7000-8000-${String(i).padStart(12, "0")}`;
      nodes.push(billNode(`00000000-0000-7000-8000-${String(i).padStart(12, "0")}`, `HB ${2000 + i}`));
      edges.push({ from: `bill:${BILL_A}`, to: key, kind: "similar", label: "Similar" });
    }
    const capped = capConnectionsGraph(`bill:${BILL_A}`, nodes, edges, CONNECTION_NODE_CAP);
    expect(capped.capped).toBe(true);
    expect(capped.omitted).toBe(nodes.length - CONNECTION_NODE_CAP);

    const merged = mergeConnectionsGraph(SAMPLE_GRAPH, SAMPLE_GRAPH, CONNECTION_NODE_CAP);
    expect(merged.capped).toBe(false);
    expect(merged.omitted).toBe(0);
  });

  it("keeps parallel edges keyed separately so the path highlights only its own edge", () => {
    const pair = { from: `bill:${BILL_A}`, to: `bill:${BILL_B}` };
    const simKey = connectionEdgeKey({ ...pair, kind: "similar" });
    const polKey = connectionEdgeKey({ ...pair, kind: "policy_same" });
    expect(simKey).not.toBe(polKey);

    const steps: ConnectionPathStep[] = [
      { node: CENTER },
      { node: billNode(BILL_B, "OR HB 2100"), via: { ...pair, kind: "similar", label: "Similar" } },
    ];
    const keys = connectionPathEdges(steps);
    expect(keys.has(simKey)).toBe(true);
    expect(keys.has(polKey)).toBe(false);
  });
});

describe("node colors follow the design spec (K-889)", () => {
  const theme = {
    surface: "#faf9f7", line: "#dcd8d0", lineStrong: "#b8b2a8", ink: "#1a2332", ink2: "#3a4556",
    muted: "#5c6573", navy: "#1f3d61", amber: "#b45309", neutral: "#847d72", s1: "#c9d5e3", s2: "#93aaca", s3: "#5d7faa",
    dem: "#2563eb", rep: "#dc2626", ind: "#6b7280", sans: "sans", mono: "mono",
  };

  it("colors legislators by party, and support/oppose positions navy/amber only", () => {
    expect(connectionNodeFill({ ...CENTER, position: "support" }, theme)).toBe(theme.navy);
    expect(connectionNodeFill({ ...CENTER, position: "oppose" }, theme)).toBe(theme.amber);
    expect(connectionNodeFill({ key: "p1", id: "1", kind: "person", label: "D", sublabel: "", href: "/p/1", party: "dem" }, theme)).toBe(theme.dem);
    expect(connectionNodeFill({ key: "p2", id: "2", kind: "person", label: "R", sublabel: "", href: "/p/2", party: "rep" }, theme)).toBe(theme.rep);
    expect(connectionNodeFill({ key: "p3", id: "3", kind: "person", label: "I", sublabel: "", href: "/p/3", party: "ind" }, theme)).toBe(theme.ind);
  });

  it("keeps bills, committees, and statutes on the neutral palette", () => {
    expect(connectionNodeFill({ ...CENTER, position: null }, theme)).toBe(theme.s2);
    expect(connectionNodeFill({ key: "c", id: "4", kind: "committee", label: "Ways & Means", sublabel: "", href: "/c/4" }, theme)).toBe(theme.muted);
    expect(connectionNodeFill({ key: "s", id: "5", kind: "statute", label: "19.65.010", sublabel: "", href: "/s/5" }, theme)).toBe(theme.s3);
  });

  it("truncates long labels and hits nodes with a forgiving radius", () => {
    expect(truncateLabel("A very long committee name that exceeds twenty four characters", 24).length).toBeLessThanOrEqual(24);
    const sim = new Map<string, SimNode>([
      [`bill:${BILL_A}`, { id: `bill:${BILL_A}`, x: 100, y: 50, vx: 0, vy: 0, r: 14, fx: null, fy: null }],
      [`bill:${BILL_B}`, { id: `bill:${BILL_B}`, x: 300, y: 50, vx: 0, vy: 0, r: 10, fx: null, fy: null }],
    ]);
    const view = { x: 20, y: 10, k: 1 };
    expect(hitTestConnection(SAMPLE_GRAPH.nodes, `bill:${BILL_A}`, sim, view, 128, 64)).toBe(`bill:${BILL_A}`);
    expect(hitTestConnection(SAMPLE_GRAPH.nodes, `bill:${BILL_A}`, sim, view, 500, 500)).toBeNull();
  });

  it("keeps the semantic fill in every interaction state (centre, expanded, selected)", () => {
    const republican: ConnectionNode = { key: "person:r", id: "r", kind: "person", label: "R", sublabel: "", href: "/p/r", party: "rep" };
    const fills: string[] = [];
    let fillStyle = "";
    const ctx = new Proxy({} as CanvasRenderingContext2D, {
      get(_t, prop) {
        if (prop === "measureText") return () => ({ width: 10 });
        if (prop === "fill") return () => fills.push(fillStyle);
        return () => {};
      },
      set(_t, prop, value) {
        if (prop === "fillStyle") fillStyle = String(value);
        return true;
      },
    });
    drawConnectionFrame(ctx, 100, 100, 1, {
      centerKey: "person:r",
      view: { x: 0, y: 0, k: 1 },
      theme,
      nodes: [republican],
      edges: [],
      sim: new Map([["person:r", { id: "person:r", x: 10, y: 10, vx: 0, vy: 0, r: 14, fx: null, fy: null }]]),
      expanded: new Set(["person:r"]),
      pinned: new Set(),
      loadingKeys: new Set(),
      selectedKey: "person:r",
      hoverKey: null,
      pathKeys: new Set(),
      reduceMotion: true,
      now: 0,
    });
    // The node's body is filled with the party color even though it is centre, expanded, and selected.
    expect(fills).toContain(theme.rep);
    expect(fills).not.toContain(theme.navy);
  });
});

describe("the interaction model (K-889)", () => {
  it("holds a dragged node under the pointer while neighbours settle", () => {
    const { nodes, links } = buildConnectionsSim(SAMPLE_GRAPH, `bill:${BILL_A}`);
    const compiled = compileLinks(nodes, links);
    const target = nodes.find((n) => n.id === `bill:${BILL_B}`)!;
    target.fx = 220;
    target.fy = -90;
    let alpha = 1;
    for (let i = 0; i < 60 && alpha > 0; i++) {
      simTickCompiled(nodes, compiled, alpha);
      alpha = coolAlpha(alpha);
    }
    expect(target.x).toBe(220);
    expect(target.y).toBe(-90);
  });

  it("zooms around the pointer and fits every point on 0", () => {
    const view = { x: 40, y: -20, k: 1.2 };
    const before = zoomAt(view, 2.5, 300, 200);
    expect(before.k).toBe(2.5);
    const pts = [{ x: -500, y: -100 }, { x: 900, y: 300 }, { x: 0, y: 0 }];
    const v = fitView(pts, 800, 500, 48);
    for (const p of pts) {
      const sx = p.x * v.k + v.x;
      const sy = p.y * v.k + v.y;
      expect(sx).toBeGreaterThanOrEqual(47.9);
      expect(sy).toBeGreaterThanOrEqual(47.9);
    }
  });

  it("navigates on double-click and keeps pan, zoom, and keyboard controls", () => {
    const src = readFileSync("components/ConnectionsExplorer.tsx", "utf8");
    expect(src).toContain("DOUBLE_CLICK_MS");
    expect(src).toContain("useSoftNav");
    expect(src).toContain("nav(node.href)");
    expect(src).toContain('addEventListener("wheel", onWheel, { passive: false })');
    expect(src).toContain("setPointerCapture(e.pointerId)");
    expect(src).toContain('e.key === "0"');
    expect(src).toContain("hitTestConnection");
    expect(src).toContain("drawConnectionFrame");
  });

  it("renders Web/Tree/Table, the table, and the inspector before scripts run", () => {
    const html = renderToStaticMarkup(<ConnectionsExplorer initialGraph={SAMPLE_GRAPH} />);
    expect(html).toContain("WA HB 1427");
    expect(html).toContain("OR HB 2100");
    expect(html).toContain("Other state, 86%, both expands");
    expect(html).toContain("Primary sponsor");
    expect(html).toContain("workspace: support");
    expect(html).toContain("Web");
    expect(html).toContain("Tree");
    expect(html).toContain("Table");
  });
});

describe("the side panel never moves the footer (K-889)", () => {
  const css = readFileSync(new URL("../app/styles/dashboards.css", import.meta.url), "utf8");
  it("caps the inspector at the canvas height on desktop and fixes its height on phones", () => {
    expect(css).toMatch(/\.conn-stage-row \{ --conn-canvas-h: clamp\(480px, 72vh, 840px\);/);
    expect(css).toMatch(/\.conn-canvas \{[^}]*height: var\(--conn-canvas-h/);
    expect(css).toMatch(/\.conn-inspector \{[^}]*max-height: calc\(var\(--conn-canvas-h\) \+ 2px\);/);
    expect(css).toMatch(/\.conn-inspector \{ flex: none; width: auto; max-width: none; height: 340px; max-height: none; \}/);
  });
});

describe("labels never pile up when the web is zoomed out (K-889)", () => {
  it("orders the centre, selected and hovered labels first", () => {
    const nodes = [{ key: "a" }, { key: "b" }, { key: "c" }, { key: "d" }];
    expect(labelOrder(nodes, "c", "d", "b")).toEqual([2, 3, 1, 0]);
    expect(labelOrder(nodes, null, null, null)).toEqual([0, 1, 2, 3]);
  });
  it("detects overlapping label boxes and leaves touching ones alone", () => {
    expect(boxesOverlap({ x0: 0, x1: 10, y0: 0, y1: 10 }, { x0: 5, x1: 15, y0: 5, y1: 15 })).toBe(true);
    expect(boxesOverlap({ x0: 0, x1: 10, y0: 0, y1: 10 }, { x0: 10, x1: 20, y0: 0, y1: 10 })).toBe(false);
  });
});
