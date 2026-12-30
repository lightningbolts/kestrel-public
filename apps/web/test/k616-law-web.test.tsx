// K-616 (decision 0642): the law web moves like a graph app's: zoom around the pointer, fit,
// a force layout that settles with no overlaps, parts opened last get their room, deeper parts
// load from a public route, and the "List every title" block is a table.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { WEB_CANVAS_NODE_CAP, expandAllOrder, placeLabels, placeRadialLabels, radialLayout, visibleWeb, webHeading, zoomTier } from "@/components/StatuteWeb";
import { displayHeading } from "@/lib/data/statutes";
import { billScreenRadius, hitTestBillGraph } from "@/lib/bills/billCanvas";
import { webExpandable, webNode, type WebNode } from "@/lib/statutes/views";
import { hitTestWeb, screenNodeRadius } from "@/lib/statutes/webCanvas";
import {
  ALPHA_MIN,
  ZOOM_MAX,
  ZOOM_MIN,
  compileLinks,
  coolAlpha,
  fitView,
  nodeRadius,
  simTick,
  simTickCompiled,
  toWorld,
  zoomAt,
  type SimLink,
  type SimNode,
} from "@/lib/statutes/webSim";

const read = (p: string) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const part = (cite: string, parent: string | null, level: WebNode["level"] = "chapter", children?: number): WebNode => ({
  cite,
  level,
  parent,
  heading: `Heading of ${cite}`,
  sectionCount: 10,
  bills: 0,
  href: `/law/us/${encodeURIComponent(cite)}`,
  ...(children === undefined ? {} : { children }),
});

describe("the camera", () => {
  it("keeps the point under the pointer still while zooming, within the limits", () => {
    const view = { x: 40, y: -20, k: 1.2 };
    const before = toWorld(view, 300, 200);
    const zoomed = zoomAt(view, 2.5, 300, 200);
    const after = toWorld(zoomed, 300, 200);
    expect(after.x).toBeCloseTo(before.x, 6);
    expect(after.y).toBeCloseTo(before.y, 6);
    expect(zoomAt(view, 100, 0, 0).k).toBe(ZOOM_MAX);
    expect(zoomAt(view, 0.001, 0, 0).k).toBe(ZOOM_MIN);
  });

  it("fits every point inside the screen with room to spare", () => {
    const pts = [{ x: -500, y: -100 }, { x: 900, y: 300 }, { x: 0, y: 0 }];
    const v = fitView(pts, 800, 500, 48);
    for (const p of pts) {
      const sx = p.x * v.k + v.x;
      const sy = p.y * v.k + v.y;
      expect(sx).toBeGreaterThanOrEqual(47.9);
      expect(sx).toBeLessThanOrEqual(800 - 47.9);
      expect(sy).toBeGreaterThanOrEqual(47.9);
      expect(sy).toBeLessThanOrEqual(500 - 47.9);
    }
    // A single part is not blown up past 1.6x.
    expect(fitView([{ x: 0, y: 0 }], 800, 500).k).toBeLessThanOrEqual(1.6);
  });
});

describe("the force layout", () => {
  const settle = (nodes: SimNode[], links: SimLink[]) => {
    let alpha = 1;
    let ticks = 0;
    while (alpha > 0 && ticks < 1000) {
      simTick(nodes, links, alpha);
      alpha = coolAlpha(alpha);
      ticks++;
    }
    return ticks;
  };
  const make = (n: number): SimNode[] =>
    Array.from({ length: n }, (_, i) => ({ id: `n${i}`, x: (i % 3) * 0.1, y: 0, vx: 0, vy: 0, r: 6, fx: null, fy: null }));

  it("cools to a stop", () => {
    expect(coolAlpha(ALPHA_MIN / 2)).toBe(0);
    const ticks = settle(make(30), []);
    expect(ticks).toBeLessThan(400);
  });

  it("spreads parts that start on one point so no two circles overlap", () => {
    const nodes = make(40);
    const links: SimLink[] = nodes.slice(1).map((n) => ({ source: "n0", target: n.id, kind: "tree" }));
    settle(nodes, links);
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const d = Math.hypot(nodes[i]!.x - nodes[j]!.x, nodes[i]!.y - nodes[j]!.y);
        expect(d).toBeGreaterThan(nodes[i]!.r + nodes[j]!.r);
      }
    }
    // Children stay near their parent: tree springs hold them within a few rest lengths.
    for (const n of nodes.slice(1)) expect(Math.hypot(n.x - nodes[0]!.x, n.y - nodes[0]!.y)).toBeLessThan(400);
  });

  it("holds a dragged part under the pointer", () => {
    const nodes = make(5);
    nodes[2]!.fx = 120;
    nodes[2]!.fy = -80;
    simTick(nodes, [], 0.5);
    expect(nodes[2]!.x).toBe(120);
    expect(nodes[2]!.y).toBe(-80);
  });

  it("draws a section small and a big chapter larger, within bounds", () => {
    expect(nodeRadius(0, true)).toBeLessThan(nodeRadius(0, false));
    expect(nodeRadius(10_000, false)).toBeLessThanOrEqual(22);
    expect(nodeRadius(400, false)).toBeGreaterThan(nodeRadius(4, false));
  });
});

describe("which parts are drawn", () => {
  const roots = [part("T1", null, "title"), part("T2", null, "title")];
  const kids: Record<string, WebNode[]> = {
    T1: Array.from({ length: 8 }, (_, i) => part(`T1-${i}`, "T1")),
    T2: Array.from({ length: 8 }, (_, i) => part(`T2-${i}`, "T2")),
    "T2-0": [part("T2-0-s", "T2-0", "section")],
  };

  it("gives the part opened last its room when the cap is reached", () => {
    const { nodes, capped } = visibleWeb(roots, kids, ["T1", "T2"], 12);
    expect(capped).toBe(true);
    expect(nodes.filter((n) => n.parent === "T2")).toHaveLength(8);
    expect(nodes).toHaveLength(12);
  });

  it("opens a part only when its own node is drawn, at any depth", () => {
    expect(visibleWeb(roots, kids, ["T2-0"]).nodes.map((n) => n.cite)).toEqual(["T1", "T2"]);
    const deep = visibleWeb(roots, kids, ["T2", "T2-0"]).nodes.map((n) => n.cite);
    expect(deep).toContain("T2-0-s");
  });

  it("lets any structural part open, but not a section or a part the source lists as empty", () => {
    expect(webExpandable(part("C", null, "chapter"))).toBe(true);
    expect(webExpandable(part("C", null, "chapter", 0))).toBe(false);
    expect(webExpandable(part("S", null, "section"))).toBe(false);
  });

  it("carries the child count from a children read into the web node", () => {
    const n = webNode("us", {
      cite: "5 U.S.C. Chapter 83",
      level: "chapter",
      parentCite: "5 U.S.C.",
      heading: "Retirement",
      officialUrl: "",
      removed: false,
      depth: 2,
      sectionCount: 120,
      children: 9,
      bills: 3,
      activityAt: null,
    });
    expect(n.children).toBe(9);
    expect(n.href.startsWith("/law/us/")).toBe(true);
  });
});

describe("deeper parts load on click", () => {
  const route = read("app/api/statutes/[state]/children/route.ts");

  it("serves a part's children from a public, cached, read-only route", () => {
    expect(route).toContain("route.public(");
    expect(route).toContain("statuteChildren(");
    expect(route).toContain("statuteReferenceEdges(");
    expect(route).toContain("sharedRead(");
    expect(route).toMatch(/s-maxage=\d+/);
  });

  it("is what the web fetches, with the page's session", () => {
    const web = read("components/StatuteWeb.tsx");
    expect(web).toContain("/api/statutes/${encodeURIComponent(abbr)}/children?");
    expect(web).toContain('params.set("session", session)');
    for (const page of ["app/(public)/law/[state]/page.tsx", "app/(public)/law/[state]/[cite]/page.tsx"]) {
      expect(read(page)).toMatch(/<StatuteWeb\s+abbr=\{[^}]+\}\s+session=\{sessionIdText\}/);
    }
  });

  it("zooms on the wheel without scrolling the page, and drags with pointer capture", () => {
    const web = read("components/StatuteWeb.tsx");
    expect(web).toContain('addEventListener("wheel", onWheel, { passive: false })');
    expect(web).toContain("setPointerCapture(e.pointerId)");
    expect(read("app/styles/dashboards.css")).toMatch(/\.law-web-svg \{[^}]*touch-action: none/);
  });
});

describe("the list of every title", () => {
  it("is a table with the part, its name, and its bills, on the band and not in a card", () => {
    const page = read("app/(public)/law/[state]/page.tsx");
    expect(page).toContain('<details className="more law-every">');
    expect(page).toContain('<table className="t law-every-table">');
    expect(page).toContain('<th scope="col" className="num">');
    expect(page).not.toContain("law-table-list");
  });
});

describe("headings in reading case", () => {
  it("keeps real Roman numerals and title-cases words made of the same letters", () => {
    expect(displayHeading("CIVIL SERVICE FUNCTIONS AND RESPONSIBILITIES")).toBe("Civil Service Functions and Responsibilities");
    expect(displayHeading("TITLE XLVII")).toBe("Title XLVII");
    expect(displayHeading("PART III, GENERAL")).toBe("Part III, General");
    expect(displayHeading("LIVID MILD DIM")).toBe("Livid Mild Dim");
  });

  it("cuts a web label's heading with an ellipsis", () => {
    const n = part("5 U.S.C. pt. II", "5 U.S.C.");
    expect(webHeading({ ...n, heading: "CIVIL SERVICE FUNCTIONS AND RESPONSIBILITIES" }, 20)).toBe("Civil Service Funct…");
  });
});

describe("label placement", () => {
  const box = (id: string, x: number, y: number, priority: number, must = false) => ({ id, x, y, w: 60, h: 14, priority, must });

  it("drops a label that would overprint a higher-priority one", () => {
    const shown = placeLabels([box("small", 10, 0, 1), box("big", 0, 0, 5), box("far", 200, 0, 0)]);
    expect([...shown].sort()).toEqual(["big", "far"]);
  });

  it("always draws the chosen part's label", () => {
    const shown = placeLabels([box("big", 0, 0, 5), box("chosen", 10, 0, 0, true)]);
    expect(shown.has("chosen")).toBe(true);
  });
});

describe("expand all, collapse all, and zero-flicker camera", () => {
  const roots = [part("T1", null, "title"), part("T2", null, "title"), part("T3", null, "section")];
  const kids: Record<string, WebNode[]> = {
    T1: [part("T1-a", "T1", "chapter"), part("T1-b", "T1", "chapter")],
    T2: [part("T2-a", "T2", "chapter"), part("T2-b", "T2", "chapter"), part("T2-c", "T2", "chapter")],
    "T1-a": [part("T1-a-1", "T1-a", "section")],
  };

  it("expands visible parts breadth-first up to the node cap and skips sections", () => {
    const all = expandAllOrder(roots, kids, [], 100);
    expect(all.order).toEqual(["T1", "T2", "T1-a"]);
    expect(all.capped).toBe(false);
    expect(all.count).toBe(9);

    const capped = expandAllOrder(roots, kids, [], 6);
    expect(capped.capped).toBe(true);
    expect(capped.count).toBe(6);
    expect(capped.order).toEqual(["T1", "T2"]);
  });

  it("preserves already-open cites when expanding all", () => {
    const res = expandAllOrder(roots, kids, ["T2"], 100);
    expect(res.order[0]).toBe("T2");
    expect(res.order).toContain("T1");
    expect(res.order).toContain("T1-a");
  });

  it("produces identical positions with pre-compiled links", () => {
    const a: SimNode[] = Array.from({ length: 12 }, (_, i) => ({
      id: `n${i}`,
      x: i * 10,
      y: (i % 3) * 15,
      vx: 0,
      vy: 0,
      r: 8,
      fx: null,
      fy: null,
    }));
    const b: SimNode[] = a.map((n) => ({ ...n }));
    const links: SimLink[] = a.slice(1).map((n) => ({ source: "n0", target: n.id, kind: "tree" }));
    const compiled = compileLinks(b, links);
    simTick(a, links, 0.8);
    simTickCompiled(b, compiled, 0.8);
    for (let i = 0; i < a.length; i++) {
      expect(b[i]!.x).toBeCloseTo(a[i]!.x, 10);
      expect(b[i]!.y).toBeCloseTo(a[i]!.y, 10);
    }
  });

  it("keeps radial tree coordinates bounded when all roots are expanded", () => {
    const expanded = new Set(["T1", "T2", "T1-a"]);
    const pts = radialLayout(roots, kids, expanded);
    expect(pts.size).toBe(9);
    for (const p of pts.values()) {
      expect(Math.hypot(p.x - 450, p.y - 280)).toBeLessThan(2000);
    }
  });

  it("culls crowded radial labels in dense Tree mode while preserving focused and well-spaced labels", () => {
    const crowded = [
      { id: "inner", sx: 0, sy: 0, hasOpenChildren: true, priority: 100, must: false },
      { id: "inner-focus", sx: 5, sy: 0, hasOpenChildren: true, priority: 0, must: true },
      { id: "p1", sx: 100, sy: 0, hasOpenChildren: false, priority: 10, must: false },
      { id: "p2", sx: 104, sy: 2, hasOpenChildren: false, priority: 5, must: false },
      { id: "p3", sx: 100, sy: 24, hasOpenChildren: false, priority: 5, must: false },
    ];
    // Zoomed out: ringGapPx = 13.5 (< 56), so inner parent yields, p2 is too close to p1, focus always shows.
    const out = placeRadialLabels(crowded, 13.5, 15);
    expect(out.has("inner")).toBe(false);
    expect(out.has("inner-focus")).toBe(true);
    expect(out.has("p1")).toBe(true);
    expect(out.has("p2")).toBe(false);
    expect(out.has("p3")).toBe(true);

    // Zoomed in: ringGapPx = 90 (>= 56) and points spread out, so inner parent shows too.
    const zoomed = placeRadialLabels(
      crowded.map((c) => ({ ...c, sx: c.sx * 6, sy: c.sy * 6 })),
      90,
      15,
    );
    expect(zoomed.has("inner")).toBe(true);
    expect(zoomed.has("p1")).toBe(true);
    expect(zoomed.has("p2")).toBe(true);
    expect(zoomed.has("p3")).toBe(true);
  });

  it("renders on a Retina Canvas with forgiving hit-testing and zero SVG DOM thrash", () => {
    expect(zoomTier(0.4)).toBe(0);
    expect(zoomTier(0.9)).toBe(1);
    expect(zoomTier(1.5)).toBe(2);
    expect(screenNodeRadius(10, 0.2, "web")).toBeGreaterThanOrEqual(4);

    const sim = new Map<string, SimNode>([
      ["T1", { id: "T1", x: 100, y: 50, vx: 0, vy: 0, r: 10, fx: null, fy: null }],
      ["T2", { id: "T2", x: 300, y: 50, vx: 0, vy: 0, r: 10, fx: null, fy: null }],
    ]);
    const view = { x: 20, y: 10, k: 1 };
    // Exact center of T1 is (120, 60); clicking 10 px away still hits T1 cleanly.
    expect(hitTestWeb(roots, [], sim, view, "web", 128, 64)).toBe("T1");
    expect(hitTestWeb(roots, [], sim, view, "web", 200, 200)).toBeNull();

    const web = read("components/StatuteWeb.tsx");
    expect(web).toContain("Expand all");
    expect(web).toContain("Collapse all");
    expect(web).toContain("Organize");
    expect(web).toContain("Unpin");
    expect(web).toContain("<canvas");
    expect(web).toContain("drawWebFrame");
    expect(web).toContain("devicePixelRatio");
    expect(WEB_CANVAS_NODE_CAP).toBeGreaterThanOrEqual(2000);
    // The zoom cluster (with Full screen) now lives in the shared GraphControls (K-891).
    expect(read("lib/graph/GraphControls.tsx")).toContain("Full screen");
  });

  it("scales physics with a spatial grid above 220 nodes and powers the bill connections Canvas Web/Tree view", () => {
    const many: SimNode[] = Array.from({ length: 260 }, (_, i) => ({
      id: `n${i}`,
      x: Math.cos(i) * (50 + (i % 40) * 8),
      y: Math.sin(i) * (50 + (i % 40) * 8),
      vx: 0,
      vy: 0,
      r: 7,
      fx: null,
      fy: null,
    }));
    const links: SimLink[] = many.slice(1).map((n, i) => ({ source: `n${Math.floor(i / 5)}`, target: n.id, kind: "tree" }));
    const compiled = compileLinks(many, links);
    for (let t = 0; t < 20; t++) simTickCompiled(many, compiled, 0.5);
    for (const n of many) {
      expect(Number.isFinite(n.x)).toBe(true);
      expect(Number.isFinite(n.y)).toBe(true);
    }

    expect(billScreenRadius(true, 1)).toBeGreaterThan(billScreenRadius(false, 1));
    const billSim = new Map<string, SimNode>([
      ["b1", { id: "b1", x: 0, y: 0, vx: 0, vy: 0, r: 14, fx: null, fy: null }],
    ]);
    const billNodes = [
      { id: "b1", abbr: "wa", session: "2025-26", sessionName: "2025-26", identifier: "HB 1001", title: "Test", path: "/bills/wa/2025-26/hb-1001" },
    ];
    expect(hitTestBillGraph(billNodes, "b1", billSim, { x: 200, y: 200, k: 1 }, 205, 204)).toBe("b1");

    const billGraph = read("components/BillGraph.tsx");
    expect(billGraph).toContain("Expand all");
    expect(billGraph).toContain("Collapse all");
    expect(billGraph).toContain("Organize");
    expect(billGraph).toContain("Unpin");
    expect(billGraph).toContain("<canvas");
    expect(billGraph).toContain("drawBillGraphFrame");
  });

  it("keeps hover calm without screen-wide dimming and supports 1-request bulk Expand all", () => {
    expect(read("lib/statutes/webCanvas.ts")).not.toContain("isDim");
    expect(read("lib/bills/billCanvas.ts")).not.toContain("isDim");
    expect(read("app/api/statutes/[state]/children/route.ts")).toContain("statuteChildrenBatch");
    expect(read("components/StatuteWeb.tsx")).toContain("fetchChildrenBatch");
  });
});
