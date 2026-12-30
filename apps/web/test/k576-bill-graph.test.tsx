// K-576: bill connections graph — data queries, directionality, similar cap, List and Graph views,
// node cap, view switch address preservation, empty-link omission, and workspace position overlay.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import {
  billGraph,
  type BillGraphData,
  type BillGraphEdge,
  type BillGraphNode,
  type GraphQueryClient,
} from "@/lib/data/billGraph";
import { billGraphOverlay } from "@/lib/data/billGraphOverlay";
import {
  BILL_GRAPH_NODE_CAP,
  billLinksHref,
  billLinksMineHref,
  capBillGraph,
  mergeBillGraph,
  parseBillLinksView,
  radialBillLayout,
  truncateLabel,
} from "@/lib/bills/graphView";
import { BillConnections, BillConnectionsList } from "@/components/BillConnections";
import { BillGraph } from "@/components/BillGraph";
import { placeBillEdgeLabels } from "@/lib/bills/billCanvas";
import type { SimNode } from "@/lib/statutes/webSim";

// Mock the shared workspace helper so we verify billGraphOverlay reads through inWorkspace (rules 15 & 16).
const mockInWorkspace = vi.hoisted(() => vi.fn());
vi.mock("@/lib/db", () => ({
  inWorkspace: mockInWorkspace,
}));

const CENTER_ID = "00000000-0000-0000-0000-000000000001";
const COMP_ID = "00000000-0000-0000-0000-000000000002";
const PRIOR_ID = "00000000-0000-0000-0000-000000000003";
const REPL_ID = "00000000-0000-0000-0000-000000000004";
const SIM_IDS = [
  "00000000-0000-0000-0000-000000000011",
  "00000000-0000-0000-0000-000000000012",
  "00000000-0000-0000-0000-000000000013",
  "00000000-0000-0000-0000-000000000014",
  "00000000-0000-0000-0000-000000000015",
  "00000000-0000-0000-0000-000000000016",
];
const OTHER_STATE_ID = "00000000-0000-0000-0000-000000000020";

function makeNode(id: string, identifier: string, abbr = "wa", session = "2025-26", title = "A bill title"): BillGraphNode {
  return {
    id,
    identifier,
    title,
    abbr,
    session,
    sessionName: `${session} Regular`,
    path: `/bills/${abbr}/${session}/${identifier.toLowerCase().replace(/\s+/g, "-")}`,
  };
}

describe("billGraph data function", () => {
  it("reads links in both directions, skips null related ids, and caps similar edges at top 5 with similarity >= 0.5", async () => {
    const queries: string[] = [];
    const fakeClient = {
      query: async (sql: string, params?: unknown[]) => {
        queries.push(sql);
        if (sql.includes("from core.bills b") && !sql.includes("bill_relations") && !sql.includes("related_bills")) {
          expect(params).toEqual([CENTER_ID]);
          return {
            rows: [
              {
                id: CENTER_ID,
                identifier: "HB 1001",
                title: "Concerning clean energy standards",
                abbr: "wa",
                session: "2025-26",
                sessionName: "2025-26 Regular",
                path: "/bills/wa/2025-26/hb-1001",
              },
            ],
          };
        }
        if (sql.includes("from core.bill_relations")) {
          // Return outgoing companion, incoming prior_session, outgoing replaced_by, and a row with null otherId (should be skipped).
          return {
            rows: [
              {
                otherId: COMP_ID,
                identifier: "SB 5001",
                title: "Companion clean energy bill",
                abbr: "wa",
                session: "2025-26",
                sessionName: "2025-26 Regular",
                path: "/bills/wa/2025-26/sb-5001",
                kind: "companion",
                direction: "out",
              },
              {
                otherId: PRIOR_ID,
                identifier: "HB 1001",
                title: "Earlier session clean energy bill",
                abbr: "wa",
                session: "2023-24",
                sessionName: "2023-24 Regular",
                path: "/bills/wa/2023-24/hb-1001",
                kind: "prior_session",
                direction: "in",
              },
              {
                otherId: REPL_ID,
                identifier: "HB 1999",
                title: "Replacement bill",
                abbr: "wa",
                session: "2025-26",
                sessionName: "2025-26 Regular",
                path: "/bills/wa/2025-26/hb-1999",
                kind: "replaced_by",
                direction: "out",
              },
              {
                otherId: null,
                identifier: null,
                title: null,
                abbr: null,
                session: null,
                sessionName: null,
                path: null,
                kind: "companion",
                direction: "out",
              },
            ],
          };
        }
        if (sql.includes("from core.related_bills")) {
          // 6 rows >= 0.5 plus 1 row < 0.5; billGraph must keep only top 5 by rank with similarity >= 0.5.
          return {
            rows: [
              {
                otherId: SIM_IDS[0],
                identifier: "HB 1010",
                title: "Similar 1",
                abbr: "wa",
                session: "2025-26",
                sessionName: "2025-26 Regular",
                path: "/bills/wa/2025-26/hb-1010",
                sameJurisdiction: true,
                rank: 1,
                similarity: 0.91,
                computedAt: new Date("2026-12-05T10:00:00Z"),
              },
              {
                otherId: OTHER_STATE_ID,
                identifier: "HB 202",
                title: "Oregon model bill",
                abbr: "or",
                session: "2025",
                sessionName: "2025 Regular",
                path: "/bills/or/2025/hb-202",
                sameJurisdiction: false,
                rank: 1,
                similarity: 0.84,
                computedAt: new Date("2026-12-05T11:00:00Z"),
              },
              {
                otherId: SIM_IDS[1],
                identifier: "HB 1011",
                title: "Similar 2",
                abbr: "wa",
                session: "2025-26",
                sessionName: "2025-26 Regular",
                path: "/bills/wa/2025-26/hb-1011",
                sameJurisdiction: true,
                rank: 2,
                similarity: 0.78,
                computedAt: new Date("2026-12-05T10:00:00Z"),
              },
              {
                otherId: SIM_IDS[2],
                identifier: "HB 1012",
                title: "Similar 3",
                abbr: "wa",
                session: "2025-26",
                sessionName: "2025-26 Regular",
                path: "/bills/wa/2025-26/hb-1012",
                sameJurisdiction: true,
                rank: 3,
                similarity: 0.72,
                computedAt: new Date("2026-12-05T10:00:00Z"),
              },
              {
                otherId: SIM_IDS[3],
                identifier: "HB 1013",
                title: "Similar 4",
                abbr: "wa",
                session: "2025-26",
                sessionName: "2025-26 Regular",
                path: "/bills/wa/2025-26/hb-1013",
                sameJurisdiction: true,
                rank: 4,
                similarity: 0.65,
                computedAt: new Date("2026-12-05T10:00:00Z"),
              },
              {
                otherId: SIM_IDS[4],
                identifier: "HB 1014",
                title: "Similar 5 (should be dropped by top-5 cap)",
                abbr: "wa",
                session: "2025-26",
                sessionName: "2025-26 Regular",
                path: "/bills/wa/2025-26/hb-1014",
                sameJurisdiction: true,
                rank: 5,
                similarity: 0.55,
                computedAt: new Date("2026-12-05T10:00:00Z"),
              },
              {
                otherId: SIM_IDS[5],
                identifier: "HB 1015",
                title: "Too low similarity",
                abbr: "wa",
                session: "2025-26",
                sessionName: "2025-26 Regular",
                path: "/bills/wa/2025-26/hb-1015",
                sameJurisdiction: true,
                rank: 2,
                similarity: 0.42,
                computedAt: new Date("2026-12-05T10:00:00Z"),
              },
            ],
          };
        }
        return { rows: [] };
      },
    };

    const result = await billGraph(fakeClient as unknown as GraphQueryClient, CENTER_ID);
    expect(result).not.toBeNull();
    expect(result!.centerId).toBe(CENTER_ID);
    expect(result!.hasRelations).toBe(true);
    expect(result!.hasRelated).toBe(true);
    expect(result!.relatedAt).toBe("2026-12-05T11:00:00.000Z");

    // Relations: companion, prior_session (from incoming), replaces (from replaced_by)
    const relEdges = result!.edges.filter((e) => !e.kind.startsWith("similar"));
    expect(relEdges).toEqual([
      { from: CENTER_ID, to: COMP_ID, kind: "companion" },
      { from: PRIOR_ID, to: CENTER_ID, kind: "prior_session" },
      { from: REPL_ID, to: CENTER_ID, kind: "replaces" },
    ]);

    // Similar edges: capped at 5, all similarity >= 0.5, includes both state and other-state
    const simEdges = result!.edges.filter((e) => e.kind.startsWith("similar"));
    expect(simEdges).toHaveLength(5);
    expect(simEdges.every((e) => (e.similarity ?? 0) >= 0.5)).toBe(true);
    expect(simEdges.some((e) => e.to === OTHER_STATE_ID && e.kind === "similar_other_state")).toBe(true);
    expect(simEdges.some((e) => e.to === SIM_IDS[4])).toBe(false);
    expect(simEdges.some((e) => e.to === SIM_IDS[5])).toBe(false);

    // Queries check removed_at is null and both directions
    expect(queries.some((q) => q.includes("r.related_bill_id = $1"))).toBe(true);
    expect(queries.some((q) => q.includes("removed_at is null"))).toBe(true);
  });
});

describe("BillConnections views, cap, and addresses", () => {
  const sampleGraph: BillGraphData = {
    centerId: CENTER_ID,
    nodes: [
      makeNode(CENTER_ID, "HB 1001", "wa", "2025-26", "Clean energy standards"),
      makeNode(PRIOR_ID, "HB 1001", "wa", "2023-24", "Clean energy standards (prior)"),
      makeNode(COMP_ID, "SB 5001", "wa", "2025-26", "Senate clean energy companion"),
      makeNode(SIM_IDS[0]!, "HB 1010", "wa", "2025-26", "Grid storage standards"),
      makeNode(OTHER_STATE_ID, "HB 202", "or", "2025", "Oregon clean grid act"),
    ],
    edges: [
      { from: CENTER_ID, to: PRIOR_ID, kind: "prior_session" },
      { from: CENTER_ID, to: COMP_ID, kind: "companion" },
      { from: CENTER_ID, to: SIM_IDS[0]!, kind: "similar_state", similarity: 0.87 },
      { from: CENTER_ID, to: OTHER_STATE_ID, kind: "similar_other_state", similarity: 0.64 },
    ],
    relatedAt: "2026-12-05T11:00:00.000Z",
    hasRelations: true,
    hasRelated: true,
  };

  it("renders the four headings and similarity percents in the List view", () => {
    const html = renderToStaticMarkup(<BillConnectionsList graph={sampleGraph} />);
    expect(html).toContain("Same bill in earlier sessions");
    expect(html).toContain("Companion bills");
    expect(html).toContain("Similar bills in this state");
    expect(html).toContain("Similar bills in other states");
    expect(html).toContain("87%");
    expect(html).toContain("64%");
    expect(html).toContain("SB 5001");
    expect(html).toContain("OR HB 202");
  });

  it("keeps ?links= and ?mine= in the view switch", () => {
    expect(parseBillLinksView("list")).toBe("list");
    expect(parseBillLinksView("graph")).toBe("graph");
    expect(parseBillLinksView("invalid")).toBe("graph");
    expect(billLinksHref("/bills/wa/2025-26/hb-1001", "list")).toBe("/bills/wa/2025-26/hb-1001?links=list");
    expect(billLinksHref("/bills/wa/2025-26/hb-1001", "graph", true)).toBe("/bills/wa/2025-26/hb-1001?links=graph&mine=1");
    expect(billLinksMineHref("/bills/wa/2025-26/hb-1001", "list", false)).toBe("/bills/wa/2025-26/hb-1001?links=list&mine=1");
    expect(billLinksMineHref("/bills/wa/2025-26/hb-1001", "list", true)).toBe("/bills/wa/2025-26/hb-1001?links=list");

    const html = renderToStaticMarkup(
      <BillConnections
        graph={sampleGraph}
        billPath="/bills/wa/2025-26/hb-1001"
        view="list"
        mine
        workspace={{ slug: "acme", name: "Acme" }}
        overlay={null}
        billSource={{ adapter: "wa-wslws", asOf: new Date("2026-12-05T12:00:00Z") }}
        timeZone="America/Los_Angeles"
      />,
    );
    expect(html).toContain('href="/bills/wa/2025-26/hb-1001?links=graph&amp;mine=1"');
    expect(html).toContain('href="/bills/wa/2025-26/hb-1001?links=list&amp;mine=1"');
    expect(html).toContain("Showing my positions");

    const htmlOff = renderToStaticMarkup(
      <BillConnections
        graph={sampleGraph}
        billPath="/bills/wa/2025-26/hb-1001"
        view="graph"
        mine={false}
        workspace={{ slug: "acme", name: "Acme" }}
        overlay={null}
        billSource={{ adapter: "wa-wslws", asOf: new Date("2026-12-05T12:00:00Z") }}
        timeZone="America/Los_Angeles"
      />,
    );
    expect(htmlOff).toContain("My positions");
  });

  it("renders nothing when a bill has no links", () => {
    const empty: BillGraphData = {
      centerId: CENTER_ID,
      nodes: [makeNode(CENTER_ID, "HB 1001")],
      edges: [],
      relatedAt: null,
      hasRelations: false,
      hasRelated: false,
    };
    const html = renderToStaticMarkup(
      <BillConnections
        graph={empty}
        billPath="/bills/wa/2025-26/hb-1001"
        view="graph"
        mine={false}
        workspace={null}
        overlay={null}
        billSource={{ adapter: "wa-wslws", asOf: new Date("2026-12-05T12:00:00Z") }}
        timeZone="America/Los_Angeles"
      />,
    );
    expect(html).toBe("");
  });

  it("caps the graph at 150 nodes and shows the List fallback before scripts run", () => {
    const nodes: BillGraphNode[] = [makeNode(CENTER_ID, "HB 1001")];
    const edges: BillGraphEdge[] = [];
    for (let i = 0; i < 180; i++) {
      const id = `00000000-0000-0000-0000-${String(i + 100).padStart(12, "0")}`;
      nodes.push(makeNode(id, `HB ${2000 + i}`));
      edges.push({ from: CENTER_ID, to: id, kind: "companion" });
    }
    const capped = capBillGraph(CENTER_ID, nodes, edges, BILL_GRAPH_NODE_CAP);
    expect(capped.nodes).toHaveLength(BILL_GRAPH_NODE_CAP);
    expect(capped.capped).toBe(true);

    const merged = mergeBillGraph(
      { centerId: CENTER_ID, nodes: nodes.slice(0, 140), edges: edges.slice(0, 139), relatedAt: null, hasRelations: true, hasRelated: false },
      { centerId: nodes[1]!.id, nodes: nodes.slice(140), edges: edges.slice(139), relatedAt: null, hasRelations: true, hasRelated: false },
      BILL_GRAPH_NODE_CAP,
    );
    expect(merged.nodes).toHaveLength(BILL_GRAPH_NODE_CAP);
    expect(merged.capped).toBe(true);

    // Before hydration (scripts off), BillGraph renders the list fallback and cap note if capped.
    const html = renderToStaticMarkup(
      <BillGraph
        initial={{ ...sampleGraph, nodes, edges }}
        overlay={null}
        listHref="/bills/wa/2025-26/hb-1001?links=list"
        fallback={<p>List fallback</p>}
      />,
    );
    expect(html).toContain("List fallback");
    expect(html).toContain("first 150 connected bills");

    // Radial layout places center in the middle and truncates long labels cleanly.
    const pts = radialBillLayout(CENTER_ID, sampleGraph.nodes, sampleGraph.edges);
    expect(pts.get(CENTER_ID)).toEqual({ x: 450, y: 280, ring: 0, angle: 0 });
    expect(truncateLabel("A very long bill title that exceeds twenty four characters", 24).length).toBeLessThanOrEqual(24);
  });
});

describe("billGraphOverlay workspace positions", () => {
  it("reads tracked bills and workspace positions through the shared inWorkspace helper", async () => {
    mockInWorkspace.mockImplementation(async (_userId: string, slug: string, fn: (tx: unknown) => Promise<unknown>) => {
      const tx = {
        ws: { id: "ws-1", slug, name: "Acme Lobbying" },
        client: {
          query: async () => ({
            rows: [
              { billId: CENTER_ID, tracked: true, grade: "support" },
              { billId: COMP_ID, tracked: true, grade: "oppose" },
              { billId: PRIOR_ID, tracked: true, grade: "monitor" },
            ],
          }),
        },
      };
      return fn(tx);
    });

    const overlay = await billGraphOverlay("user-1", "acme", [CENTER_ID, COMP_ID, PRIOR_ID, OTHER_STATE_ID]);
    expect(mockInWorkspace).toHaveBeenCalledWith("user-1", "acme", expect.any(Function), { readOnly: true });
    expect(overlay.workspace).toEqual({ slug: "acme", name: "Acme Lobbying" });
    expect(overlay.positions[CENTER_ID]).toBe("support");
    expect(overlay.positions[COMP_ID]).toBe("oppose");
    expect(overlay.positions[PRIOR_ID]).toBe("none");
    expect(overlay.positions[OTHER_STATE_ID]).toBe("untracked");
  });
});

describe("placeBillEdgeLabels collision avoidance (K-640)", () => {
  const edgeText = (kind: BillGraphEdge["kind"], similarity?: number) => {
    if (kind === "companion") return "Companion";
    if (kind === "prior_session") return "Earlier session";
    if (kind === "replaces") return "Replaces";
    if (kind === "similar_state") return similarity !== undefined ? `Similar, ${Math.round(similarity * 100)}%` : "Similar";
    return similarity !== undefined ? `Other state, ${Math.round(similarity * 100)}%` : "Other state";
  };

  function simAt(id: string, x: number, y: number): SimNode {
    return { id, x, y, vx: 0, vy: 0, r: 10, fx: null, fy: null };
  }

  it("merges parallel edges between the same bill pair into one combined label without overlap", () => {
    const nodes = [makeNode(CENTER_ID, "A 3585", "nj", "222"), makeNode(PRIOR_ID, "S 2543", "nj", "221")];
    const edges: BillGraphEdge[] = [
      { from: CENTER_ID, to: PRIOR_ID, kind: "similar_state", similarity: 0.62 },
      { from: PRIOR_ID, to: CENTER_ID, kind: "prior_session" },
    ];
    const sim = new Map<string, SimNode>([
      [CENTER_ID, simAt(CENTER_ID, 100, 200)],
      [PRIOR_ID, simAt(PRIOR_ID, 420, 200)],
    ]);

    const placed = placeBillEdgeLabels(edges, nodes, CENTER_ID, sim, { x: 0, y: 0, k: 1 }, null, edgeText);
    expect(placed).toHaveLength(1);
    expect(placed[0]!.text).toBe("Earlier session · Similar, 62%");
  });

  it("keeps crossing-edge labels non-overlapping by relocating or culling colliding labels", () => {
    const nodes = [
      makeNode(CENTER_ID, "A 3585", "nj", "222"),
      makeNode(PRIOR_ID, "S 2543", "nj", "221"),
      makeNode(COMP_ID, "S 2129", "nj", "222"),
      makeNode(REPL_ID, "A 4001", "nj", "222"),
    ];
    // Two edges crossing right at (260, 200): horizontal and vertical.
    const edges: BillGraphEdge[] = [
      { from: CENTER_ID, to: PRIOR_ID, kind: "prior_session" },
      { from: CENTER_ID, to: PRIOR_ID, kind: "similar_state", similarity: 0.62 },
      { from: COMP_ID, to: REPL_ID, kind: "similar_state", similarity: 0.5 },
    ];
    const sim = new Map<string, SimNode>([
      [CENTER_ID, simAt(CENTER_ID, 60, 200)],
      [PRIOR_ID, simAt(PRIOR_ID, 460, 200)],
      [COMP_ID, simAt(COMP_ID, 260, 20)],
      [REPL_ID, simAt(REPL_ID, 260, 380)],
    ]);

    const placed = placeBillEdgeLabels(edges, nodes, CENTER_ID, sim, { x: 0, y: 0, k: 1 }, null, edgeText);
    expect(placed).toHaveLength(2);
    const [a, b] = placed;
    const overlaps = !(
      a!.box.right + 4 < b!.box.left ||
      a!.box.left - 4 > b!.box.right ||
      a!.box.bottom + 4 < b!.box.top ||
      a!.box.top - 4 > b!.box.bottom
    );
    expect(overlaps).toBe(false);
  });
});
